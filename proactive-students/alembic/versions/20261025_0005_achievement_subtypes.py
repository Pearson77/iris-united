"""Category-specific fixed tariffs and reviewer-assessed achievements."""
from alembic import op
import sqlalchemy as sa

revision = "0005_achievement_subtypes"
down_revision = "0004_achievement_rubric"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("achievements", sa.Column("scoring_mode", sa.String(16), nullable=True), schema="proactive")
    op.add_column("achievements", sa.Column("subtype_code", sa.String(40), nullable=True), schema="proactive")
    op.add_column("achievements", sa.Column("subtype_title", sa.String(200), nullable=False, server_default=""), schema="proactive")
    # Existing submissions keep their own base and coefficients, including v1 pending submissions.
    connection = op.get_bind()
    for code, title, points in (
        ("project_work", "Проектно-трудовая деятельность", 0),
        ("competitions", "Соревнования, олимпиады и хакатоны", 3),
        ("academic", "Учебно-научная деятельность", 3),
        ("community", "Общественная активность и организаторство", 2),
        ("sport_creativity", "Спорт, творчество и личное развитие", 1),
        ("other", "Иные достижения", 0),
    ):
        connection.execute(sa.text("UPDATE proactive.achievement_categories SET title=:title, default_points=:points WHERE code=:code"),
                           dict(code=code, title=title, points=points))


def downgrade():
    raise RuntimeError("Reconcile subtype-based submissions before downgrading")
