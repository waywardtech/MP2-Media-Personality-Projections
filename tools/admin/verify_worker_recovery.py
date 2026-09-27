#!/usr/bin/env python3
"""Opt-in DEV-01 crash/retry gate. Run with WSL's Python 3; no Docker socket mount.

Creates synthetic test evidence, kills only the validated MP2 CPU worker, restarts it
in a finally block, and checks heartbeat retry plus canonical-key uniqueness.
Never cancels workflows, touches private fixtures, or deletes application data.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import urllib.request
from typing import Any

API = "http://127.0.0.1:8000"
WORKER = "mp2-worker-cpu-1"
FIXTURE = "/media/bench-60s-720p-12.mp4"


def command(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=30).stdout


def temporal(*args: str) -> Any:
    return json.loads(command(
        "docker", "exec", "mp2-temporal-1", "temporal", "workflow", *args,
        "--address", "temporal:7233", "--command-timeout", "15s", "--output", "json"))


def running() -> set[str]:
    rows = temporal("list", "--query", "ExecutionStatus = 'Running'")
    return {row["execution"]["workflowId"] for row in rows}


def api(path: str, body: dict[str, Any] | None = None) -> Any:
    request = urllib.request.Request(
        API + path, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def contains_heartbeat_timeout(value: Any) -> bool:
    if isinstance(value, dict):
        return value.get("timeoutType") == "TIMEOUT_TYPE_HEARTBEAT" or any(
            contains_heartbeat_timeout(item) for item in value.values())
    return isinstance(value, list) and any(contains_heartbeat_timeout(item) for item in value)


def unique(rows: list[dict[str, Any]], key: Any, label: str) -> int:
    keys = [key(row) for row in rows]
    if len(keys) != len(set(keys)):
        raise RuntimeError(f"duplicate canonical {label}")
    return len(keys)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-synthetic-interruption", action="store_true", required=True)
    parser.parse_args()
    api("/ready")
    if running():
        raise RuntimeError("refusing fault injection while another workflow is active")
    worker = json.loads(command("docker", "inspect", WORKER))[0]
    labels = worker["Config"]["Labels"]
    if labels.get("com.docker.compose.project") != "mp2" or labels.get(
        "com.docker.compose.service") != "worker-cpu" or not worker["State"]["Running"]:
        raise RuntimeError("worker identity/running-state guard failed")
    container_id = worker["Id"]
    work = api("/v1/media", {
        "title": "Synthetic worker-recovery gate", "work_type": "benchmark",
        "edition_label": "fault-injection"})
    asset = api(f"/v1/media/{work['id']}/assets", {
        "local_path": FIXTURE, "provenance_class": "synthetic",
        "rights_access_class": "redistributable", "retention_class": "ephemeral"})
    run = api(f"/v1/media/{work['id']}/analyze", {
        "source_asset_id": asset["id"], "parameters": {"suite": "worker-recovery"}})
    run_id, workflow_id = run["id"], run["workflow_id"]
    print(json.dumps({"event": "started", "run_id": run_id,
                      "workflow_id": workflow_id, "image": worker["Image"]}), flush=True)

    deadline = time.monotonic() + 300
    killed_activity = None
    last_report = 0.0
    while time.monotonic() < deadline:
        description = temporal("describe", "--workflow-id", workflow_id)
        for pending in description.get("pendingActivities", []):
            name = pending.get("activityType", {}).get("name")
            if name not in {"ExtractVisual", "ExtractAudio"}:
                continue
            if pending.get("state") != "PENDING_ACTIVITY_STATE_STARTED":
                continue
            if not pending.get("lastHeartbeatTime"):
                continue
            if running() != {workflow_id}:
                raise RuntimeError("another workflow appeared; worker will not be interrupted")
            if json.loads(command("docker", "inspect", WORKER))[0]["Id"] != container_id:
                raise RuntimeError("worker was replaced by another operator; refusing interruption")
            killed_activity = {"name": name, "id": pending["activityId"],
                               "attempt": pending["attempt"],
                               "last_heartbeat": pending["lastHeartbeatTime"]}
            print(json.dumps({"event": "interrupting", **killed_activity}), flush=True)
            try:
                command("docker", "kill", "--signal", "KILL", container_id)
            finally:
                command("docker", "start", container_id)
            break
        if killed_activity:
            break
        if api(f"/v1/analysis-runs/{run_id}")["status"] in {
            "evidence_ready", "superseded", "failed"
        }:
            break
        if time.monotonic() - last_report > 15:
            print("Waiting for a heartbeating synthetic extraction activity...", flush=True)
            last_report = time.monotonic()
        time.sleep(0.5)
    if killed_activity is None:
        raise RuntimeError(f"no eligible interruption point found; inspect {workflow_id}")

    killed_at = time.monotonic()
    last_report = 0.0
    while time.monotonic() - killed_at < 600:
        status = api(f"/v1/analysis-runs/{run_id}")["status"]
        if status in {"evidence_ready", "superseded", "failed"}:
            break
        if time.monotonic() - last_report > 15:
            elapsed = time.monotonic() - killed_at
            print(f"Recovering: {status}, {elapsed:.0f}s after kill", flush=True)
            last_report = time.monotonic()
        time.sleep(2)
    else:
        raise RuntimeError(f"recovery deadline exceeded; inspect {workflow_id}")
    if status != "evidence_ready":
        raise RuntimeError(f"recovery ended as {status}")

    history = temporal("show", "--workflow-id", workflow_id)
    events = history["events"]
    schedule_id = next(event["eventId"] for event in events if
                       event.get("activityTaskScheduledEventAttributes", {}).get(
                           "activityId") == killed_activity["id"])
    attempts = [event["activityTaskStartedEventAttributes"] for event in events if
                event.get("activityTaskStartedEventAttributes", {}).get(
                    "scheduledEventId") == schedule_id]
    if not attempts or max(int(event.get("attempt", 1)) for event in attempts) < 2:
        raise RuntimeError("history did not prove a retried interrupted activity")
    if not contains_heartbeat_timeout(attempts):
        raise RuntimeError("history did not prove heartbeat-timeout recovery")

    evidence = api(f"/v1/analysis-runs/{run_id}/evidence")
    measurements = unique(evidence["measurements"], lambda m: (
        m["metric"], m["segment_id"], m["extractor"]["id"], m["extractor"]["version"]),
        "measurements")
    segments = unique(evidence["segments"], lambda s: (s["kind"], s["start_ms"], s["end_ms"]),
                      "segments")
    claims = unique(evidence["evidence_claims"], lambda c: (c["segment_id"], c["claim_type"]),
                    "claims")
    executions = evidence["model_executions"]
    if not claims or len(executions) != segments:
        raise RuntimeError("missing or duplicated semantic executions")
    if any(e["execution_location"] != "local" or e["estimated_cost"] != 0 for e in executions):
        raise RuntimeError("local-only execution invariant failed")
    print(json.dumps({
        "event": "passed", "run_id": run_id, "status": status,
        "recovered_in_seconds": round(time.monotonic() - killed_at, 1),
        "interrupted_activity": killed_activity, "measurements": measurements,
        "segments": segments, "claims": claims, "executions": len(executions),
        "duplicate_natural_keys": 0, "heartbeat_retry_verified": True,
    }), flush=True)


if __name__ == "__main__":
    main()
