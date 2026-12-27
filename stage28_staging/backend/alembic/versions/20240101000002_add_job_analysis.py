"""Add analysis column to jobs table."""
from alembic import op
import sqlalchemy as sa

revision = "20240101000002"
down_revision = "20240101000001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "jobs",
        sa.Column(
            "analysis",
            sa.JSON(),
            nullable=True,
            comment="AI analysis results: {match_score, skills_match, experience_match, culture_fit, key_differences}",
        ),
    )


def downgrade():
    op.drop_column("jobs", "analysis")
