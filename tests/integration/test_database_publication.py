"""Opt-in PostgreSQL regressions in uniquely named, disposable databases.

MP2_RUN_DATABASE_TESTS=1 and MP2_DATABASE_URL must point at a development PostgreSQL
role with CREATEDB. Never migrates, truncates, or drops the configured application DB.
"""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from mp2_domain.models import AnalysisRun, Base, Measurement, MediaEdition, MediaWork, SourceAsset
from mp2_orchestrator import activities

pytestmark = pytest.mark.skipif(
    os.getenv("MP2_RUN_DATABASE_TESTS") != "1",
    reason="opt-in disposable PostgreSQL database tests",
)


@pytest.fixture
def database(monkeypatch):
    base = make_url(os.environ["MP2_DATABASE_URL"])
    name = f"mp2_test_{uuid.uuid4().hex}"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = base.set(database=name)
    engine = create_engine(url)
    monkeypatch.setenv("MP2_DATABASE_URL", url.render_as_string(hide_password=False))
    try:
        yield engine
    finally:
        engine.dispose()
        # name is generated locally, not supplied by an environment variable or caller.
        assert name.startswith("mp2_test_") and len(name) == 41
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}"'))
        admin.dispose()


def _asset(session):
    work = MediaWork(title="Publication regression", work_type="synthetic", metadata_json={})
    session.add(work)
    session.flush()
    edition = MediaEdition(media_work_id=work.id, edition_label="test")
    session.add(edition)
    session.flush()
    asset = SourceAsset(
        media_edition_id=edition.id, object_key=f"test/{uuid.uuid4()}", sha256="0" * 64,
        size_bytes=1, provenance_class="synthetic", rights_access_class="redistributable",
        retention_class="project", probe_json={},
    )
    session.add(asset)
    session.flush()
    return work, asset


def test_fresh_upgrade_matches_columns_and_downgrades(database):
    command.upgrade(Config("alembic.ini"), "head")
    actual = inspect(database)
    assert set(actual.get_table_names()) == set(Base.metadata.tables) | {"alembic_version"}
    for table in Base.metadata.sorted_tables:
        columns = {c["name"]: c for c in actual.get_columns(table.name)}
        assert set(columns) == set(table.columns.keys())
        for column in table.columns:
            assert columns[column.name]["nullable"] == column.nullable
    assert any(fk["referred_table"] == "analysis_run"
               for fk in actual.get_foreign_keys("analysis_run"))
    command.downgrade(Config("alembic.ini"), "base")
    assert inspect(database).get_table_names() == ["alembic_version"]


def test_upgrade_from_0002_preserves_existing_analysis(database):
    command.upgrade(Config("alembic.ini"), "0002_idempotency")
    run_id = uuid.uuid4()
    with Session(database) as session:
        work, asset = _asset(session)
        session.execute(text(
            "INSERT INTO analysis_run "
            "(id, version, media_work_id, source_asset_id, status, parameters) "
            "VALUES (:id, 1, :work, :asset, 'evidence_ready', '{}')"),
            {"id": run_id, "work": work.id, "asset": asset.id})
        session.commit()
    command.upgrade(Config("alembic.ini"), "head")
    with Session(database) as session:
        run = session.get(AnalysisRun, run_id)
        assert run.status == "evidence_ready"
        assert run.superseded_by_id is None
        assert run.superseded_at is None


def test_concurrent_publication_and_overlapping_retry(database, monkeypatch):
    command.upgrade(Config("alembic.ini"), "head")
    with Session(database) as session:
        work, asset = _asset(session)
        runs = [
            AnalysisRun(media_work_id=work.id, source_asset_id=asset.id, status="running",
                        parameters={}, created_at=datetime.now(UTC) + timedelta(seconds=i))
            for i in range(2)
        ]
        session.add_all(runs)
        session.flush()
        ids, asset_id = [run.id for run in runs], asset.id
        session.commit()

    barrier = Barrier(2)

    @contextmanager
    def scope():
        with Session(database) as session:
            barrier.wait(timeout=15)
            yield session
            session.commit()

    monkeypatch.setattr(activities, "session_scope", scope)

    def publish(run_id):
        return activities.assemble_evidence(
            {"analysis_run_id": str(run_id), "source_asset_id": str(asset_id)})

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(publish, ids))
    with Session(database) as session:
        older, newer = [session.get(AnalysisRun, run_id) for run_id in ids]
        assert older.status == "superseded" and older.superseded_by_id == newer.id
        assert newer.status == "evidence_ready" and newer.superseded_by_id is None
        hashes = {m.id: m.content_hash for m in session.scalars(select(Measurement)).all()}
        assert len(hashes) == 2
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, [ids[0], ids[0]]))
    assert all(result["publication_status"] == "superseded" for result in results)
    with Session(database) as session:
        assert {m.id: m.content_hash for m in session.scalars(select(Measurement))} == hashes


def test_failed_publication_rolls_back_supersession(database, monkeypatch):
    command.upgrade(Config("alembic.ini"), "head")
    with Session(database) as session:
        work, asset = _asset(session)
        old = AnalysisRun(media_work_id=work.id, source_asset_id=asset.id,
                          status="evidence_ready", parameters={},
                          created_at=datetime.now(UTC) - timedelta(minutes=1))
        new = AnalysisRun(media_work_id=work.id, source_asset_id=asset.id,
                          status="running", parameters={})
        session.add_all([old, new])
        session.flush()
        old_id, new_id, asset_id = old.id, new.id, asset.id
        session.commit()

    @contextmanager
    def scope():
        with Session(database) as session, session.begin():
            yield session

    def fail(*args, **kwargs):
        raise RuntimeError("simulated persistence failure")

    monkeypatch.setattr(activities, "session_scope", scope)
    monkeypatch.setattr(activities, "upsert_measurement", fail)
    with pytest.raises(RuntimeError, match="simulated"):
        activities.assemble_evidence(
            {"analysis_run_id": str(new_id), "source_asset_id": str(asset_id)})
    with Session(database) as session:
        old = session.get(AnalysisRun, old_id)
        assert old.status == "evidence_ready" and old.superseded_by_id is None
        assert session.get(AnalysisRun, new_id).status == "running"
