"""AnalyzeMediaWorkflow.

The activity boundaries are fixed now, including the ones deferred past M4, so that later
milestones extend the pipeline rather than reshape it. Workflow inputs carry IDs and
version references only; media bytes never enter Temporal.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy


@dataclass
class AnalyzeMediaInput:
    analysis_run_id: str
    source_asset_id: str
    contract_version: int


# (activity name, task queue, start-to-close timeout minutes)
ACTIVITIES: tuple[tuple[str, str, int], ...] = (
    ("ValidateSource", "mp2-io", 5),
    # These three each materialize the source from object storage before doing their own
    # work. For a feature-length master that download alone runs to tens of minutes, and a
    # timeout mid-download is not recoverable by retrying: the retry starts the transfer
    # again from zero and hits the same wall. Budget for the transfer, not just the work.
    ("ProbeAndHash", "mp2-io", 120),
    ("NormalizeAsset", "mp2-cpu", 120),
    # Visual analysis reads a mezzanine, never the master: OpenCV cannot decode every
    # format MP2 is handed, and it fails silently rather than raising.
    ("BuildAnalysisMezzanine", "mp2-cpu", 120),
    ("SegmentShots", "mp2-cpu", 90),
    ("ExtractVisual", "mp2-cpu", 120),
    ("ExtractAudio", "mp2-cpu", 60),
    ("Transcribe", "mp2-cpu", 120),
    ("BuildScenePackets", "mp2-cpu", 30),
    ("InterpretSemantics", "mp2-semantic", 120),
    ("AssembleEvidence", "mp2-cpu", 15),
    # --- M0-M4 stops at evidence readiness. Boundaries below are declared, not implemented.
    ("CalculateGenome", "mp2-cpu", 30),
    ("BuildProjections", "mp2-cpu", 30),
    ("ValidateAnalysis", "mp2-cpu", 15),
    ("PublishVersion", "mp2-review", 15),
)

EVIDENCE_READY_BOUNDARY = 11

RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=60),
    maximum_attempts=5,
)


@workflow.defn
class AnalyzeMediaWorkflow:
    def __init__(self) -> None:
        self._state: dict[str, Any] = {}

    @workflow.query(name="progress")
    def progress(self) -> dict[str, Any]:
        """Queryable progress, so a long analysis can be inspected without polling the DB."""
        return {
            "completed": self._state.get("completed", []),
            "warnings": self._state.get("warnings", []),
            "segment_count": len(self._state.get("segment_ids", [])),
        }

    @workflow.run
    async def run(self, value: AnalyzeMediaInput) -> dict[str, Any]:
        self._state = {
            "analysis_run_id": value.analysis_run_id,
            "source_asset_id": value.source_asset_id,
            "contract_version": value.contract_version,
        }

        async def execute(step: tuple[str, str, int]) -> dict[str, Any]:
            name, queue, timeout_minutes = step
            return await workflow.execute_activity(
                name, self._state, task_queue=queue,
                start_to_close_timeout=timedelta(minutes=timeout_minutes),
                heartbeat_timeout=timedelta(seconds=60),
                retry_policy=RETRY,
            )

        try:
            steps = iter(ACTIVITIES[:EVIDENCE_READY_BOUNDARY])
            for step in steps:
                # Histories recorded before this patch must retain their sequential commands.
                if step[0] != "ExtractVisual" or not workflow.patched("parallel-av-v1"):
                    self._state = await execute(step)
                    continue

                audio = next(steps, ("", "", 0))
                if audio[0] != "ExtractAudio":
                    raise RuntimeError("Expected paired audio extraction")
                # Both readers depend on completed shot boundaries. Neither modifies
                # the other's inputs. Drain both before recording any terminal failure.
                results = await asyncio.gather(
                    execute(step), execute(audio), return_exceptions=True
                )
                for index, result in enumerate(results):
                    if isinstance(result, BaseException):
                        raise result
                    field = ("visual_segments", "audio_segments")[index]
                    if field in result:
                        self._state[field] = result[field]
                    for field in ("completed", "warnings"):
                        if field in result:
                            self._state[field] = list(dict.fromkeys(
                                [*self._state.get(field, []), *result[field]]
                            ))
                    self._state.setdefault("activity_timings_ms", {}).update(
                        result.get("activity_timings_ms", {})
                    )
        except Exception as exc:
            # Record terminal failure against the run so the API reflects reality.
            await workflow.execute_activity(
                "MarkRunFailed",
                {"analysis_run_id": value.analysis_run_id, "error": repr(exc)[:500]},
                task_queue="mp2-io",
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            raise

        return {
            **self._state,
            "status": self._state.get("publication_status", "evidence_ready"),
            "deferred_activities": [a[0] for a in ACTIVITIES[EVIDENCE_READY_BOUNDARY:]],
        }
