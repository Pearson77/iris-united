"""Department leadership and educational-work staff review their students' achievements."""
from alembic import op
import sqlalchemy as sa

revision = "0044_proactive_review_unit"
down_revision = "0043_secondary_bindings"
branch_labels = None
depends_on = None

CODE = "proactive.achievements.review.unit"
ROLES = ("department_head", "deputy_department_head", "educational_work_responsible")


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("""INSERT INTO users.permissions(code,description)
        VALUES (:code,'Проверка достижений студентов своей кафедры')
        ON CONFLICT (code) DO NOTHING"""), {"code": CODE})
    for role in ROLES:
        connection.execute(sa.text("""INSERT INTO users.role_permissions(role_id,permission_id)
            SELECT r.id,p.id FROM users.roles r CROSS JOIN users.permissions p
            WHERE r.code=:role AND p.code=:code
            ON CONFLICT (role_id,permission_id) DO NOTHING"""), {"role": role, "code": CODE})


def downgrade():
    connection = op.get_bind()
    connection.execute(sa.text("""DELETE FROM users.role_permissions
        WHERE permission_id IN (SELECT id FROM users.permissions WHERE code=:code)"""), {"code": CODE})
    connection.execute(sa.text("DELETE FROM users.permissions WHERE code=:code"), {"code": CODE})
