"""Add evidence, screenshots, and manual-review columns to automation_run_items.

Revision ID: 20240101000013
Revises: 20240101000012
Create Date: 2026-12-22
"""
from alembic import op
import sqlalchemy as sa

revision = "20240101000013"
down_revision = "20240101000012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("automation_run_items", sa.Column("evidence_summary", sa.JSON(), nullable=True))
    op.add_column("automation_run_items", sa.Column("screenshots", sa.JSON(), nullable=True))
    op.add_column("automation_run_items", sa.Column("manual_review_reason", sa.Text(), nullable=True))
    op.add_column("automation_run_items", sa.Column("review_status", sa.String(length=40), nullable=True))
    op.add_column("automation_run_items", sa.Column("review_completed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("automation_run_items", "review_completed_at")
    op.drop_column("automation_run_items", "review_status")
    op.drop_column("automation_run_items", "manual_review_reason")
    op.drop_column("automation_run_items", "screenshots")
    op.drop_column("automation_run_items", "evidence_summary")
