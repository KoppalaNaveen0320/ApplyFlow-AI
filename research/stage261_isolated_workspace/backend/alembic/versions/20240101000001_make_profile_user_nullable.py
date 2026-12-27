"""Make profile user_id nullable."""
from alembic import op
import sqlalchemy as sa

revision = "20240101000001"
down_revision = "20240101000000"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("profiles", "user_id", existing_type=sa.Integer(), nullable=True)


def downgrade():
    op.alter_column("profiles", "user_id", existing_type=sa.Integer(), nullable=False)