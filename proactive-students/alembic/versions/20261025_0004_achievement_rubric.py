"""Achievement rubric snapshots and exact fractional points."""
from alembic import op
import sqlalchemy as sa

revision = "0004_achievement_rubric"
down_revision = "0003_approved_profile_aliases"
branch_labels = None
depends_on = None

# Keep migrations independent from the future application tariff.
CATEGORIES = (
    ("project_work", "Проектно-трудовая деятельность", 5),
    ("competitions", "Конкурсы, олимпиады и хакатоны", 3),
    ("academic", "Учебно-научная деятельность", 3),
    ("community", "Общественная активность и организаторство", 2),
    ("sport_creativity", "Спорт, творчество и личное развитие", 1),
    ("other", "Иные достижения", 1),
)


def upgrade():
    op.add_column("achievement_categories", sa.Column("code", sa.String(40), nullable=True), schema="proactive")
    op.create_unique_constraint("uq_achievement_categories_code", "achievement_categories", ["code"], schema="proactive")
    for name, kind in [("base_points", sa.Integer()), ("level_code", sa.String(32)),
                       ("involvement_code", sa.String(32)), ("level_coefficient", sa.Numeric(5, 2)),
                       ("involvement_coefficient", sa.Numeric(5, 2)), ("calculated_points", sa.Numeric(12, 2))]:
        op.add_column("achievements", sa.Column(name, kind, nullable=True), schema="proactive")
    for table, column in [("achievements", "awarded_points"), ("point_transactions", "points"),
                          ("semester_results", "earned"), ("semester_results", "spent")]:
        op.alter_column(table, column, type_=sa.Numeric(12, 2), existing_type=sa.Integer(), schema="proactive")
    # Preserve old categories and every historical award; only replace the submission catalogue.
    op.execute("UPDATE proactive.achievement_categories SET is_active = false, code = 'legacy_' || id::text")
    connection = op.get_bind()
    for position, (code, title, points) in enumerate(CATEGORIES):
        connection.execute(sa.text("""INSERT INTO proactive.achievement_categories
            (code,title,description,default_points,is_active,sort)
            VALUES (:code,:title,'',:points,true,:sort)"""),
            dict(code=code, title=title, points=points, sort=position))


def downgrade():
    raise RuntimeError("Reconcile rubric submissions and fractional balances before downgrading")
