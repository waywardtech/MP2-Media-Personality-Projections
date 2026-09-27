"""Supersession, and the runs it must leave alone.

RunStatus carried a SUPERSEDED member from the start but nothing ever wrote it, so a
re-analysis left two runs for the same asset both claiming evidence_ready and neither
pointing at the other. Principle 7 requires that a new version supersede rather than
silently overwrite; these tests pin both halves of that - what gets retired, and what
does not, because over-eager supersession destroys history just as effectively.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from mp2_domain.enums import RunStatus
from mp2_domain.models import AnalysisRun, Base, Measurement, MediaEdition, MediaWork, SourceAsset
from mp2_orchestrator import activities
from mp2_orchestrator.activities import _set_status, _supersede_earlier_runs


@pytest.fixture()
def session():
    # SQLite is enough here: this behaviour is ordinary row updates, not PostgreSQL
    # semantics. The NULLS NOT DISTINCT constraints live in their own integration tests.
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _asset(session: Session, key: str) -> SourceAsset:
    work = MediaWork(id=uuid.uuid4(), title="Work", work_type="film", metadata_json={})
    edition = MediaEdition(id=uuid.uuid4(), media_work_id=work.id, edition_label="master")
    asset = SourceAsset(
        id=uuid.uuid4(), media_edition_id=edition.id, object_key=key,
        sha256="0" * 64, size_bytes=1, mime_type="video/mp4",
        provenance_class="user_supplied", rights_access_class="private",
        retention_class="project", probe_json={},
    )
    session.add_all([work, edition, asset])
    session.flush()
    return asset


def _run(session: Session, asset: SourceAsset, status: RunStatus, age_minutes: int) -> AnalysisRun:
    run = AnalysisRun(
        id=uuid.uuid4(), media_work_id=uuid.uuid4(), source_asset_id=asset.id,
        status=status.value, parameters={},
        created_at=datetime.now(UTC) - timedelta(minutes=age_minutes),
    )
    session.add(run)
    session.flush()
    return run


def test_an_earlier_published_run_is_retired_and_points_at_its_successor(session):
    asset = _asset(session, "a.mp4")
    old = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=60)
    new = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)

    superseded = _supersede_earlier_runs(session, new)

    assert superseded == [str(old.id)]
    assert old.status == RunStatus.SUPERSEDED.value
    # A bare status flip would say the run was replaced without saying by what.
    assert old.superseded_by_id == new.id
    assert old.superseded_at is not None
    assert new.status == RunStatus.EVIDENCE_READY.value
    assert new.superseded_by_id is None


def test_a_failed_run_is_left_alone(session):
    """A failure is a record of a failure, not a version that was replaced."""
    asset = _asset(session, "b.mp4")
    failed = _run(session, asset, RunStatus.FAILED, age_minutes=60)
    new = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)

    assert _supersede_earlier_runs(session, new) == []
    assert failed.status == RunStatus.FAILED.value
    assert failed.superseded_by_id is None


def test_a_run_still_in_flight_is_left_alone(session):
    """It has published nothing yet, so there is nothing to supersede."""
    asset = _asset(session, "c.mp4")
    running = _run(session, asset, RunStatus.RUNNING, age_minutes=60)
    new = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)

    assert _supersede_earlier_runs(session, new) == []
    assert running.status == RunStatus.RUNNING.value


def test_runs_over_a_different_asset_are_left_alone(session):
    """Two assets are two masters; a run over one says nothing about the other."""
    asset = _asset(session, "d.mp4")
    other = _asset(session, "e.mp4")
    unrelated = _run(session, other, RunStatus.EVIDENCE_READY, age_minutes=60)
    new = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)

    assert _supersede_earlier_runs(session, new) == []
    assert unrelated.status == RunStatus.EVIDENCE_READY.value


def test_a_later_run_is_not_retired_by_an_earlier_one(session):
    """Re-running an old analysis must not demote the newer published result."""
    asset = _asset(session, "f.mp4")
    newer = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)
    older = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=60)

    assert _supersede_earlier_runs(session, older) == []
    assert newer.status == RunStatus.EVIDENCE_READY.value
    assert older.status == RunStatus.SUPERSEDED.value
    assert older.superseded_by_id == newer.id


def test_several_earlier_runs_all_point_at_the_same_successor(session):
    asset = _asset(session, "g.mp4")
    first = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=120)
    second = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=60)
    new = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)

    superseded = _supersede_earlier_runs(session, new)

    assert set(superseded) == {str(first.id), str(second.id)}
    assert {first.superseded_by_id, second.superseded_by_id} == {new.id}


def test_supersession_is_idempotent(session):
    """Activities retry; a second pass must not rewrite what it already retired."""
    asset = _asset(session, "h.mp4")
    old = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=60)
    new = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)

    _supersede_earlier_runs(session, new)
    first_at = old.superseded_at

    # The second pass finds nothing still at evidence_ready, so it is a no-op.
    assert _supersede_earlier_runs(session, new) == []
    assert old.superseded_at == first_at
    assert old.superseded_by_id == new.id


def test_current_runs_are_findable_by_the_absence_of_a_successor(session):
    """The point of the column: 'which run is current for this asset' is now a query."""
    asset = _asset(session, "i.mp4")
    _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=60)
    new = _run(session, asset, RunStatus.EVIDENCE_READY, age_minutes=0)
    _supersede_earlier_runs(session, new)

    current = session.scalars(
        select(AnalysisRun).where(
            AnalysisRun.source_asset_id == asset.id,
            AnalysisRun.superseded_by_id.is_(None),
            AnalysisRun.status == RunStatus.EVIDENCE_READY.value,
        )
    ).all()

    assert [r.id for r in current] == [new.id]


def test_same_timestamp_has_a_stable_winner(session):
    asset = _asset(session, "tie.mp4")
    first = _run(session, asset, RunStatus.EVIDENCE_READY, 0)
    second = _run(session, asset, RunStatus.EVIDENCE_READY, 0)
    second.created_at = first.created_at
    winner, loser = sorted([first, second], key=lambda r: r.id, reverse=True)
    _supersede_earlier_runs(session, loser)
    assert winner.status == RunStatus.EVIDENCE_READY.value
    assert loser.superseded_by_id == winner.id


def test_publication_retry_preserves_summary_and_supersession(session, monkeypatch):
    @contextmanager
    def scope():
        yield session
        session.flush()

    monkeypatch.setattr(activities, "session_scope", scope)
    asset = _asset(session, "retry.mp4")
    old = _run(session, asset, RunStatus.EVIDENCE_READY, 60)
    run = _run(session, asset, RunStatus.RUNNING, 30)
    state = {"analysis_run_id": str(run.id), "source_asset_id": str(asset.id)}
    first = activities.assemble_evidence(state)
    original = session.scalar(select(Measurement).where(
        Measurement.analysis_run_id == run.id))
    original_hash = original.content_hash
    assert first["evidence_summary"]["supersedes"] == [str(old.id)]
    assert first["evidence_summary"]["measurement_count"] == 0
    retry = activities.assemble_evidence({**first, "warnings": ["must not replace evidence"]})
    assert retry["evidence_summary"] == first["evidence_summary"]

    newer = _run(session, asset, RunStatus.RUNNING, 0)
    activities.assemble_evidence({**state, "analysis_run_id": str(newer.id)})
    superseded_at = run.superseded_at
    retry = activities.assemble_evidence(state)
    assert retry["publication_status"] == RunStatus.SUPERSEDED.value
    assert retry["evidence_summary"] == first["evidence_summary"]
    assert original.content_hash == original_hash
    assert run.superseded_by_id == newer.id
    assert old.superseded_by_id == run.id  # Do not rewrite the existing lineage chain.
    # SQLite drops tzinfo on reload; PostgreSQL preserves TIMESTAMPTZ.
    assert run.superseded_at.replace(tzinfo=UTC) == superseded_at.replace(tzinfo=UTC)


@pytest.mark.parametrize("status", [RunStatus.EVIDENCE_READY, RunStatus.SUPERSEDED])
def test_delayed_failure_does_not_resurrect_or_demote_published_runs(session, status):
    asset = _asset(session, f"{status.value}.mp4")
    run = _run(session, asset, status, 0)
    assert _set_status(session, run.id, RunStatus.FAILED, "late failure") == status.value
    assert run.status == status.value
    assert run.error is None
