"""Add auth_rate_limits table for shared multi-worker authentication rate limiting."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "20240101000007"
down_revision = "20240101000006"
branch_labels = None
depends_on = None

TABLE_NAME = "auth_rate_limits"
INDEX_NAME = "ix_auth_rate_limits_bucket_key"


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if TABLE_NAME not in existing_tables:
        op.create_table(
            TABLE_NAME,
            sa.Column("bucket_key", sa.String(length=255), nullable=False),
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=True,
                server_default=sa.func.now(),
            ),
            sa.PrimaryKeyConstraint("bucket_key", name="pk_auth_rate_limits"),
        )

    existing_indexes = {idx["name"] for idx in inspector.get_indexes(TABLE_NAME)}
    if INDEX_NAME not in existing_indexes:
        op.create_index(INDEX_NAME, TABLE_NAME, ["bucket_key"], unique=True)


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if TABLE_NAME in existing_tables:
        existing_indexes = {idx["name"] for idx in inspector.get_indexes(TABLE_NAME)}
        if INDEX_NAME in existing_indexes:
            op.drop_index(INDEX_NAME, table_name=TABLE_NAME)
        op.drop_table(TABLE_NAME)
