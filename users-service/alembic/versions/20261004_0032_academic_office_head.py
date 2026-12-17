"""Add the academic office head and remove the obsolete UVISR head role."""

from alembic import op
import sqlalchemy as sa

revision = "0032_academic_office_head"
down_revision = "0031_profile_permissions_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = bind.execute(sa.text("""
        SELECT id FROM users.roles WHERE code = 'academic_office_head'
    """)).scalar_one_or_none()
    if existing is None:
        existing = bind.execute(sa.text("""
            SELECT id FROM users.roles
            WHERE trim(name) = 'Начальник УО' OR lower(trim(name)) = 'начальник уо'
            ORDER BY id LIMIT 1
        """)).scalar_one_or_none()
        if existing is not None:
            # Adopt an existing custom role without losing its holders or rights.
            bind.execute(sa.text("""
                UPDATE users.roles
                SET code = 'academic_office_head', name = 'Начальник УО',
                    description = 'Начальник учебного отдела: статистика и рассылки по всему институту',
                    level = 51, is_system = true
                WHERE id = :role_id
            """), {"role_id": existing})
    created = None
    if existing is None:
        created = bind.execute(sa.text("""
            INSERT INTO users.roles (code, name, description, level, is_system)
            VALUES ('academic_office_head', 'Начальник УО',
                    'Начальник учебного отдела: статистика и рассылки по всему институту',
                    51, true)
            RETURNING id
        """)).scalar_one()
    if created is not None:
        bind.execute(sa.text("""
            INSERT INTO users.role_permissions (role_id, permission_id)
            SELECT :role_id, rp.permission_id
            FROM users.role_permissions rp
            JOIN users.roles r ON r.id = rp.role_id
            WHERE r.code = 'academic_office'
            ON CONFLICT (role_id, permission_id) DO NOTHING
        """), {"role_id": created})

    # Foreign keys on role links use ON DELETE CASCADE. Former holders lose this
    # role; assignments are not silently converted into a different position.
    bind.execute(sa.text("""
        DELETE FROM users.roles
        WHERE (code = 'uvisr_head' OR trim(name) = 'Начальник УВИСР'
               OR lower(trim(name)) = 'начальник увиср')
          AND code <> 'academic_office_head'
    """))


def downgrade() -> None:
    # Deleted role assignments and permissions cannot be reconstructed. Keep
    # the new role as well, since it may have acquired assignments by then.
    pass
