"""Make supersession explicit and auditable.

RunStatus has carried a SUPERSEDED member since the schema was first written, but nothing
ever set it: a re-analysis of the same asset left the older run sitting at evidence_ready,
so two runs claimed to be current and neither pointed at the other. Principle 7 requires
that a new version supersede rather than silently overwrite, and a status flip alone does
not satisfy that - it records that a run was replaced without recording by what.

The pointer is therefore part of the canonical schema, not application convention. Both
columns are nullable: a run that has not been superseded genuinely has no superseding run,
and NULL is the honest representation of that.
"""

from alembic import op

revision = "0003_supersession"
down_revision = "0002_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE analysis_run
        ADD COLUMN superseded_by_id UUID NULL REFERENCES analysis_run (id),
        ADD COLUMN superseded_at TIMESTAMPTZ NULL
    """)
    op.execute("""
        CREATE INDEX ix_analysis_run_superseded_by_id
        ON analysis_run (superseded_by_id)
    """)
    # Backfill is deliberately omitted. Existing rows predate supersession being recorded,
    # and inferring which of them "should have been" superseded would be inventing history.


def downgrade() -> None:
    op.execute("DROP INDEX ix_analysis_run_superseded_by_id")
    op.execute("""
        ALTER TABLE analysis_run
        DROP COLUMN superseded_at,
        DROP COLUMN superseded_by_id
    """)
