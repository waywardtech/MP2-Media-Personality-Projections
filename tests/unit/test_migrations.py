import io
from pathlib import Path

from alembic import command
from alembic.config import Config


def test_fresh_migrations_render_without_current_model_ddl():
    output = io.StringIO()
    command.upgrade(Config("alembic.ini", output_buffer=output), "head", sql=True)
    sql = output.getvalue()
    foundation, supersession = sql.split("-- Running upgrade 0002_idempotency -> 0003_supersession")
    assert foundation.count("CREATE TABLE analysis_run") == 1
    assert "superseded_by_id" not in foundation
    assert supersession.count("ADD COLUMN superseded_by_id") == 1
    assert "UNIQUE NULLS NOT DISTINCT" in foundation
    source = Path("migrations/versions/0001_m0_m4_foundation.py").read_text()
    assert "from mp2_domain" not in source
    assert "metadata.create_all" not in source
