"""Create the historical M0-M4 schema, independent of current ORM models.

Frozen from commit 55e50d6. Do not import live metadata here: doing so creates future
columns before their migration and makes a clean installation fail on duplicate DDL.
The original unnamed natural-key constraints are retained for installed-schema parity;
revision 0002 adds the historical named counterparts.
"""

from alembic import op

revision = "0001_m0_m4"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
        CREATE TABLE extractor_definition (
            extractor_id VARCHAR(255) NOT NULL,
            extractor_version VARCHAR(128) NOT NULL,
            repeatability_class VARCHAR(2) NOT NULL,
            input_schema_version VARCHAR(64) NOT NULL,
            output_schema_version VARCHAR(64) NOT NULL,
            parameters JSON NOT NULL,
            license_record TEXT NOT NULL,
            hardware_class VARCHAR(128) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (extractor_id, extractor_version)
        )
    """)
    op.execute("""
        CREATE INDEX ix_extractor_definition_extractor_id ON extractor_definition (extractor_id)
    """)
    op.execute("""
        CREATE TABLE media_work (
            title VARCHAR(500) NOT NULL,
            work_type VARCHAR(64) NOT NULL,
            metadata_json JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id)
        )
    """)
    op.execute("""
        CREATE TABLE viewer_profile (
            subject_ref VARCHAR(255) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (subject_ref)
        )
    """)
    op.execute("""
        CREATE TABLE media_edition (
            media_work_id UUID NOT NULL,
            edition_label VARCHAR(255) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(media_work_id) REFERENCES media_work (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_media_edition_media_work_id ON media_edition (media_work_id)
    """)
    op.execute("""
        CREATE TABLE recommendation_run (
            viewer_profile_id UUID NOT NULL,
            status VARCHAR(64) NOT NULL,
            parameters JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(viewer_profile_id) REFERENCES viewer_profile (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_recommendation_run_viewer_profile_id
        ON recommendation_run (viewer_profile_id)
    """)
    op.execute("""
        CREATE TABLE user_feedback (
            viewer_profile_id UUID NOT NULL,
            media_work_id UUID NOT NULL,
            signal JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(viewer_profile_id) REFERENCES viewer_profile (id),
            FOREIGN KEY(media_work_id) REFERENCES media_work (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_user_feedback_viewer_profile_id ON user_feedback (viewer_profile_id)
    """)
    op.execute("""
        CREATE TABLE viewer_dimension (
            viewer_profile_id UUID NOT NULL,
            dimension_id VARCHAR(255) NOT NULL,
            value FLOAT NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(viewer_profile_id) REFERENCES viewer_profile (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_viewer_dimension_viewer_profile_id ON viewer_dimension (viewer_profile_id)
    """)
    op.execute("""
        CREATE TABLE viewer_signal (
            viewer_profile_id UUID NOT NULL,
            signal_type VARCHAR(128) NOT NULL,
            value JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(viewer_profile_id) REFERENCES viewer_profile (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_viewer_signal_viewer_profile_id ON viewer_signal (viewer_profile_id)
    """)
    op.execute("""
        CREATE TABLE viewer_state (
            viewer_profile_id UUID NOT NULL,
            state JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(viewer_profile_id) REFERENCES viewer_profile (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_viewer_state_viewer_profile_id ON viewer_state (viewer_profile_id)
    """)
    op.execute("""
        CREATE TABLE viewing_context (
            viewer_profile_id UUID NOT NULL,
            context JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(viewer_profile_id) REFERENCES viewer_profile (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_viewing_context_viewer_profile_id ON viewing_context (viewer_profile_id)
    """)
    op.execute("""
        CREATE TABLE recommendation_candidate (
            recommendation_run_id UUID NOT NULL,
            media_work_id UUID NOT NULL,
            rank INTEGER NOT NULL,
            score FLOAT NOT NULL,
            rationale JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(recommendation_run_id) REFERENCES recommendation_run (id),
            FOREIGN KEY(media_work_id) REFERENCES media_work (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_recommendation_candidate_recommendation_run_id
        ON recommendation_candidate (recommendation_run_id)
    """)
    op.execute("""
        CREATE TABLE source_asset (
            media_edition_id UUID NOT NULL,
            object_key TEXT NOT NULL,
            sha256 VARCHAR(64) NOT NULL,
            size_bytes BIGINT NOT NULL,
            mime_type VARCHAR(255),
            provenance_class VARCHAR(64) NOT NULL,
            rights_access_class VARCHAR(64) NOT NULL,
            retention_class VARCHAR(64) NOT NULL,
            probe_json JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(media_edition_id) REFERENCES media_edition (id),
            UNIQUE (object_key)
        )
    """)
    op.execute("""
        CREATE INDEX ix_source_asset_media_edition_id ON source_asset (media_edition_id)
    """)
    op.execute("""
        CREATE INDEX ix_source_asset_sha256 ON source_asset (sha256)
    """)
    op.execute("""
        CREATE TABLE analysis_run (
            media_work_id UUID NOT NULL,
            source_asset_id UUID,
            status VARCHAR(64) NOT NULL,
            workflow_id VARCHAR(255),
            parameters JSON NOT NULL,
            error TEXT,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(media_work_id) REFERENCES media_work (id),
            FOREIGN KEY(source_asset_id) REFERENCES source_asset (id),
            UNIQUE (workflow_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_analysis_run_media_work_id ON analysis_run (media_work_id)
    """)
    op.execute("""
        CREATE INDEX ix_analysis_run_status ON analysis_run (status)
    """)
    op.execute("""
        CREATE TABLE segment (
            source_asset_id UUID NOT NULL,
            start_ms INTEGER NOT NULL,
            end_ms INTEGER NOT NULL,
            kind VARCHAR(64) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (source_asset_id, kind, start_ms, end_ms),
            FOREIGN KEY(source_asset_id) REFERENCES source_asset (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_segment_source_asset_id ON segment (source_asset_id)
    """)
    op.execute("""
        CREATE TABLE genome_version (
            analysis_run_id UUID NOT NULL,
            status VARCHAR(64) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(analysis_run_id) REFERENCES analysis_run (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_genome_version_analysis_run_id ON genome_version (analysis_run_id)
    """)
    op.execute("""
        CREATE TABLE measurement (
            analysis_run_id UUID NOT NULL,
            segment_id UUID,
            extractor_definition_id UUID NOT NULL,
            metric VARCHAR(255) NOT NULL,
            value JSON NOT NULL,
            source_ref TEXT NOT NULL,
            content_hash VARCHAR(64) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE NULLS NOT DISTINCT
                (analysis_run_id, segment_id, extractor_definition_id, metric),
            FOREIGN KEY(analysis_run_id) REFERENCES analysis_run (id),
            FOREIGN KEY(segment_id) REFERENCES segment (id),
            FOREIGN KEY(extractor_definition_id) REFERENCES extractor_definition (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_measurement_analysis_run_id ON measurement (analysis_run_id)
    """)
    op.execute("""
        CREATE INDEX ix_measurement_metric ON measurement (metric)
    """)
    op.execute("""
        CREATE INDEX ix_measurement_segment_id ON measurement (segment_id)
    """)
    op.execute("""
        CREATE TABLE model_execution (
            analysis_run_id UUID NOT NULL,
            request_id UUID NOT NULL,
            provider_adapter VARCHAR(255) NOT NULL,
            model_tool_id VARCHAR(255) NOT NULL,
            model_tool_version VARCHAR(128) NOT NULL,
            execution_location VARCHAR(128) NOT NULL,
            parameters JSON NOT NULL,
            usage JSON NOT NULL,
            estimated_cost FLOAT NOT NULL,
            latency_ms INTEGER NOT NULL,
            confidence FLOAT,
            warnings JSON NOT NULL,
            content_hash VARCHAR(64) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(analysis_run_id) REFERENCES analysis_run (id),
            UNIQUE (request_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_model_execution_analysis_run_id ON model_execution (analysis_run_id)
    """)
    op.execute("""
        CREATE INDEX ix_model_execution_content_hash ON model_execution (content_hash)
    """)
    op.execute("""
        CREATE TABLE evidence_claim (
            analysis_run_id UUID NOT NULL,
            segment_id UUID,
            model_execution_id UUID,
            claim_type VARCHAR(255) NOT NULL,
            structured_value JSON NOT NULL,
            confidence FLOAT NOT NULL,
            evidence_refs JSON NOT NULL,
            schema_version VARCHAR(64) NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE NULLS NOT DISTINCT (analysis_run_id, segment_id, claim_type),
            FOREIGN KEY(analysis_run_id) REFERENCES analysis_run (id),
            FOREIGN KEY(segment_id) REFERENCES segment (id),
            FOREIGN KEY(model_execution_id) REFERENCES model_execution (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_evidence_claim_analysis_run_id ON evidence_claim (analysis_run_id)
    """)
    op.execute("""
        CREATE INDEX ix_evidence_claim_claim_type ON evidence_claim (claim_type)
    """)
    op.execute("""
        CREATE INDEX ix_evidence_claim_segment_id ON evidence_claim (segment_id)
    """)
    op.execute("""
        CREATE TABLE genome_value (
            genome_version_id UUID NOT NULL,
            dimension_id VARCHAR(255) NOT NULL,
            value FLOAT NOT NULL,
            confidence FLOAT NOT NULL,
            evidence_refs JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(genome_version_id) REFERENCES genome_version (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_genome_value_genome_version_id ON genome_value (genome_version_id)
    """)
    op.execute("""
        CREATE TABLE projection (
            genome_version_id UUID NOT NULL,
            projection_type VARCHAR(128) NOT NULL,
            value JSON NOT NULL,
            id UUID NOT NULL,
            version INTEGER NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(genome_version_id) REFERENCES genome_version (id)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE projection")
    op.execute("DROP TABLE genome_value")
    op.execute("DROP TABLE evidence_claim")
    op.execute("DROP TABLE model_execution")
    op.execute("DROP TABLE measurement")
    op.execute("DROP TABLE genome_version")
    op.execute("DROP TABLE segment")
    op.execute("DROP TABLE analysis_run")
    op.execute("DROP TABLE source_asset")
    op.execute("DROP TABLE recommendation_candidate")
    op.execute("DROP TABLE viewing_context")
    op.execute("DROP TABLE viewer_state")
    op.execute("DROP TABLE viewer_signal")
    op.execute("DROP TABLE viewer_dimension")
    op.execute("DROP TABLE user_feedback")
    op.execute("DROP TABLE recommendation_run")
    op.execute("DROP TABLE media_edition")
    op.execute("DROP TABLE viewer_profile")
    op.execute("DROP TABLE media_work")
    op.execute("DROP TABLE extractor_definition")
