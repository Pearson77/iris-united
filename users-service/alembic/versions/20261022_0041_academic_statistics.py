"""Academic statistics and exact group cloud links, separate from profile identity."""
from alembic import op
import sqlalchemy as sa
revision="0041_academic_statistics"
down_revision="0040_birthday_greetings"
branch_labels=None
depends_on=None
def upgrade():
    op.create_table("academic_group_reports",
        sa.Column("study_group_id",sa.Integer(),sa.ForeignKey("users.study_groups.id",ondelete="CASCADE"),primary_key=True),
        sa.Column("report_date",sa.Date(),nullable=False),sa.Column("source_name",sa.String(255),nullable=False),
        sa.Column("source_sha256",sa.String(64),nullable=False),sa.Column("workbook",sa.LargeBinary()),
        sa.Column("details",sa.JSON(),nullable=False),sa.Column("imported_at",sa.DateTime(timezone=True),nullable=False),schema="users")
    op.create_table("academic_student_metrics",
        sa.Column("study_group_id",sa.Integer(),sa.ForeignKey("users.academic_group_reports.study_group_id",ondelete="CASCADE"),primary_key=True),
        sa.Column("profile_id",sa.Integer(),sa.ForeignKey("users.profiles.id",ondelete="CASCADE"),primary_key=True),
        sa.Column("attendance_percent",sa.Float()),sa.Column("attendance_points",sa.Float()),sa.Column("average_brs",sa.Float()),
        sa.CheckConstraint("attendance_percent IS NULL OR (attendance_percent >= 0 AND attendance_percent <= 100)",name="ck_academic_attendance_percent"),schema="users")
    op.create_index("ix_users_academic_student_metrics_profile_id","academic_student_metrics",["profile_id"],schema="users")
    op.create_table("study_group_cloud_folders",
        sa.Column("study_group_id",sa.Integer(),sa.ForeignKey("users.study_groups.id",ondelete="CASCADE"),primary_key=True),
        sa.Column("cloud_folder_url",sa.String(1024),nullable=False,server_default=""),
        sa.Column("report_folder_url",sa.String(2048),nullable=False,server_default=""),
        sa.Column("cloud_path",sa.Text(),nullable=False,server_default=""),
        sa.Column("report_path",sa.Text(),nullable=False,server_default=""),
        sa.Column("cloud_folder_id",sa.String(64),nullable=False,server_default=""),
        sa.Column("report_folder_id",sa.String(64),nullable=False,server_default=""),schema="users")
def downgrade():
    op.drop_table("study_group_cloud_folders",schema="users")
    op.drop_table("academic_student_metrics",schema="users")
    op.drop_table("academic_group_reports",schema="users")
