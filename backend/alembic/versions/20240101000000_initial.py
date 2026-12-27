"""Initial migration."""
from alembic import op
import sqlalchemy as sa

revision = "20240101000000"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("full_name", sa.String(255)),
        sa.Column("hashed_password", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table("profiles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("headline", sa.String(255)),
        sa.Column("summary", sa.Text),
        sa.Column("phone", sa.String(50)),
        sa.Column("address", sa.Text),
        sa.Column("completeness", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table("documents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("filename", sa.String(500), nullable=False),
        sa.Column("original_name", sa.String(500)),
        sa.Column("category", sa.String(100)),
        sa.Column("file_type", sa.String(50)),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("url", sa.Text),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table("jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("url", sa.Text),
        sa.Column("company", sa.String(255)),
        sa.Column("title", sa.String(255)),
        sa.Column("source", sa.String(100)),
        sa.Column("location", sa.String(255)),
        sa.Column("description", sa.Text),
        sa.Column("url_status", sa.String(50), nullable=False, server_default="valid"),
        sa.Column("extraction_status", sa.String(50), nullable=False, server_default="pending"),
        sa.Column("analysis_status", sa.String(50), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table("applications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id")),
        sa.Column("company", sa.String(255)),
        sa.Column("title", sa.String(255)),
        sa.Column("job_url", sa.Text),
        sa.Column("status", sa.String(50), nullable=False, server_default="draft"),
        sa.Column("selected_resume_id", sa.Integer()),
        sa.Column("current_stage", sa.String(100), nullable=False, server_default="draft"),
        sa.Column("execution_log", sa.Text, nullable=False, server_default=""),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    op.create_table("educations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("institution", sa.String(255)),
        sa.Column("degree", sa.String(255)),
        sa.Column("field_of_study", sa.String(255)),
        sa.Column("start_year", sa.Integer()),
        sa.Column("end_year", sa.Integer()),
        sa.Column("gpa", sa.String(10)),
    )

    op.create_table("experiences",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("company", sa.String(255)),
        sa.Column("title", sa.String(255)),
        sa.Column("start_date", sa.String(50)),
        sa.Column("end_date", sa.String(50)),
        sa.Column("current", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("description", sa.Text),
    )

    op.create_table("skills",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("name", sa.String(100)),
        sa.Column("category", sa.String(50)),
        sa.Column("level", sa.Integer(), nullable=False, server_default="1"),
    )

    op.create_table("projects",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("name", sa.String(255)),
        sa.Column("description", sa.Text),
        sa.Column("technologies", sa.Text),
        sa.Column("url", sa.String(500)),
    )

    op.create_table("certifications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("name", sa.String(255)),
        sa.Column("issuer", sa.String(255)),
        sa.Column("date", sa.String(50)),
    )

    op.create_table("links",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("profile_id", sa.Integer(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("platform", sa.String(100)),
        sa.Column("url", sa.String(500)),
    )


def downgrade():
    op.drop_table("links")
    op.drop_table("certifications")
    op.drop_table("projects")
    op.drop_table("skills")
    op.drop_table("experiences")
    op.drop_table("educations")
    op.drop_table("applications")
    op.drop_table("jobs")
    op.drop_table("documents")
    op.drop_table("profiles")