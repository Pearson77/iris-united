"""Separate educational-work resource registry, no changes to personal folder URLs."""
from alembic import op
import sqlalchemy as sa
revision = "0042_staff_role_folders"
down_revision = "0041_academic_statistics"
branch_labels = None
depends_on = None
def upgrade():
    op.create_table("staff_role_folders",
        sa.Column("profile_id",sa.Integer(),sa.ForeignKey("users.profiles.id",ondelete="CASCADE"),primary_key=True),
        sa.Column("subdivision_id",sa.Integer(),sa.ForeignKey("users.subdivisions.id",ondelete="CASCADE"),primary_key=True),
        sa.Column("role_code",sa.String(64),primary_key=True),
        sa.Column("folder_url",sa.String(1024),nullable=False),
        sa.Column("cloud_account",sa.String(255),nullable=False),
        sa.Column("cloud_path",sa.Text(),nullable=False),
        sa.Column("cloud_folder_id",sa.String(64),nullable=False),
        sa.Column("source_sha256",sa.String(64),nullable=False),
        sa.Column("source_row",sa.Integer(),nullable=False),
        sa.Column("source_sheet",sa.String(128),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("role_code IN ('curator', 'educational_work_responsible')",name="ck_staff_role_folder_role"),schema="users")
def downgrade():
    bind = op.get_bind()
    bind.execute(sa.text('LOCK TABLE users.staff_role_folders IN ACCESS EXCLUSIVE MODE'))
    count = bind.execute(sa.text('SELECT count(*) FROM users.staff_role_folders')).scalar_one()
    if count:
        raise RuntimeError('Refuse to drop populated role-folder registry; preserve mappings and restore reviewed source instead')
    op.drop_table("staff_role_folders",schema="users")
