"""Личные разрешения профиля и должности лаборатории/преподавателя."""

from alembic import op
import sqlalchemy as sa

revision = "0031_profile_permissions_roles"
down_revision = "0030_backfill_offered_profiles"
branch_labels = None
depends_on = None

NEW_ROLES = (
    ("laboratory_assistant", "Лаборант", 21, "employee"),
    ("engineer", "Инженер", 22, "employee"),
    ("teacher", "Преподаватель", 25, "employee"),
    ("deputy_laboratory_head", "Зам. заведующего лабораторией", 37, "deputy_department_head"),
    ("laboratory_head", "Заведующий лабораторией", 38, "department_head"),
)


def upgrade() -> None:
    op.add_column("profiles", sa.Column("direct_permissions", sa.JSON(), nullable=False,
                                      server_default=sa.text("'[]'")), schema="users")
    op.add_column("profiles", sa.Column("denied_permissions", sa.JSON(), nullable=False,
                                      server_default=sa.text("'[]'")), schema="users")
    bind = op.get_bind()
    for code, name, level, source in NEW_ROLES:
        # Существующие кастомные роли с совпавшим кодом сохраняют свои права.
        created = bind.execute(sa.text("""
            INSERT INTO users.roles (code, name, description, level, is_system)
            VALUES (:code, :name, :name, :level, true)
            ON CONFLICT (code) DO NOTHING RETURNING id
        """), {"code": code, "name": name, "level": level}).scalar_one_or_none()
        if created is not None:
            bind.execute(sa.text("""
                INSERT INTO users.role_permissions (role_id, permission_id)
                SELECT :id, rp.permission_id FROM users.role_permissions rp
                JOIN users.roles r ON r.id = rp.role_id WHERE r.code = :source
                ON CONFLICT (role_id, permission_id) DO NOTHING
            """), {"id": created, "source": source})


def downgrade() -> None:
    # Назначения новых ролей сохраняются при откате схемы.
    op.drop_column("profiles", "direct_permissions", schema="users")
    op.drop_column("profiles", "denied_permissions", schema="users")
