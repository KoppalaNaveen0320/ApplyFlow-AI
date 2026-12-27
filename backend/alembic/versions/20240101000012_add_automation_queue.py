"""Add automation_settings and automation_run_items tables (Phase 5.8).

Revision ID: 20240101000012
Revises: 20240101000011
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa

revision = "20240101000012"
down_revision = "20240101000011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "automation_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("auto_submit_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("auto_submit_authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("is_paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("saved_answers", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_index("ix_automation_settings_id", "automation_settings", ["id"])
    op.create_index("ix_automation_settings_user_id", "automation_settings", ["user_id"], unique=True)

    op.create_table(
        "automation_run_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("application_id", sa.Integer(), nullable=True),
        sa.Column("original_url", sa.Text(), nullable=False),
        sa.Column("normalized_url", sa.Text(), nullable=False),
        sa.Column("resolved_url", sa.Text(), nullable=True),
        sa.Column("platform", sa.String(length=100), nullable=True),
        sa.Column("adapter_name", sa.String(length=60), nullable=True),
        sa.Column("company", sa.String(length=255), nullable=True),
        sa.Column("job_title", sa.String(length=255), nullable=True),
        sa.Column("processing_status", sa.String(length=60), nullable=False, server_default="queued"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("selected_resume_id", sa.Integer(), nullable=True),
        sa.Column("selected_cover_letter_id", sa.Integer(), nullable=True),
        sa.Column("confirmation_reference", sa.String(length=255), nullable=True),
        sa.Column("confirmation_evidence", sa.Text(), nullable=True),
        sa.Column("extracted_details", sa.JSON(), nullable=True),
        sa.Column("missing_fields", sa.JSON(), nullable=True),
        sa.Column("field_execution_log", sa.JSON(), nullable=True),
        sa.Column("steps_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["application_id"], ["applications.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_automation_run_items_id", "automation_run_items", ["id"])
    op.create_index("ix_automation_run_items_user_id", "automation_run_items", ["user_id"])
    op.create_index("ix_automation_run_items_job_id", "automation_run_items", ["job_id"])
    op.create_index("ix_automation_run_items_application_id", "automation_run_items", ["application_id"])
    op.create_index("ix_automation_run_items_processing_status", "automation_run_items", ["processing_status"])
    op.create_index("ix_auto_items_user_status", "automation_run_items", ["user_id", "processing_status"])
    op.create_index("ix_auto_items_user_norm_url", "automation_run_items", ["user_id", "normalized_url"])


def downgrade():
    op.drop_index("ix_auto_items_user_norm_url", table_name="automation_run_items")
    op.drop_index("ix_auto_items_user_status", table_name="automation_run_items")
    op.drop_index("ix_automation_run_items_processing_status", table_name="automation_run_items")
    op.drop_index("ix_automation_run_items_application_id", table_name="automation_run_items")
    op.drop_index("ix_automation_run_items_job_id", table_name="automation_run_items")
    op.drop_index("ix_automation_run_items_user_id", table_name="automation_run_items")
    op.drop_index("ix_automation_run_items_id", table_name="automation_run_items")
    op.drop_table("automation_run_items")

    op.drop_index("ix_automation_settings_user_id", table_name="automation_settings")
    op.drop_index("ix_automation_settings_id", table_name="automation_settings")
    op.drop_table("automation_settings")
