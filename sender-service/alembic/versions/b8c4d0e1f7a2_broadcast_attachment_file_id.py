
from alembic import op
import sqlalchemy as sa

revision = "b8c4d0e1f7a2"
down_revision = "a7f3e5c81b02"
branch_labels = None
depends_on = None


def upgrade() -> None:

    columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("broadcasts")
    }
    if "attachment_file_id" not in columns:
        op.add_column(
            "broadcasts",
            sa.Column("attachment_file_id", sa.BigInteger(), nullable=True),
        )


def downgrade() -> None:
    columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("broadcasts")
    }
    if "attachment_file_id" in columns:
        op.drop_column("broadcasts", "attachment_file_id")
