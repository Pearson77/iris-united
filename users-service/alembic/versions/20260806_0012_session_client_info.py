"""remember which device a session belongs to

«Активные сессии» показывали префикс токена — строку, по которой человек не может
узнать ни браузер, ни устройство, ни время входа. Здесь появляются поля, из которых
список становится осмысленным:

- `sid` — идентификатор устройства, общий для парных access- и refresh-сессий. Он
  переносится при ротации refresh-токена, поэтому строка в списке не «прыгает»
  каждые несколько минут, и по нему же завершается сеанс на конкретном устройстве;
- `user_agent`, `ip`, `created_at`, `last_seen_at` — то, что показывается человеку.

Все колонки nullable и без backfill: уже выданные сессии останутся «неизвестным
устройством» и вымрут сами по истечении срока.

Revision ID: 0012_session_client_info
Revises: 0011_drop_legacy_permissions
Create Date: 2026-08-06

"""

from alembic import op
import sqlalchemy as sa

revision = "0012_session_client_info"
down_revision = "0011_drop_legacy_permissions"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "access_sessions", sa.Column("sid", sa.String(36), nullable=True), schema=SCHEMA
    )
    op.create_index("ix_access_sessions_sid", "access_sessions", ["sid"], schema=SCHEMA)

    op.add_column(
        "refresh_sessions",
        sa.Column("sid", sa.String(36), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "refresh_sessions",
        sa.Column("user_agent", sa.String(255), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "refresh_sessions", sa.Column("ip", sa.String(64), nullable=True), schema=SCHEMA
    )
    op.add_column(
        "refresh_sessions",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    op.add_column(
        "refresh_sessions",
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_refresh_sessions_sid", "refresh_sessions", ["sid"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_index(
        "ix_refresh_sessions_sid", table_name="refresh_sessions", schema=SCHEMA
    )
    op.drop_column("refresh_sessions", "last_seen_at", schema=SCHEMA)
    op.drop_column("refresh_sessions", "created_at", schema=SCHEMA)
    op.drop_column("refresh_sessions", "ip", schema=SCHEMA)
    op.drop_column("refresh_sessions", "user_agent", schema=SCHEMA)
    op.drop_column("refresh_sessions", "sid", schema=SCHEMA)

    op.drop_index("ix_access_sessions_sid", table_name="access_sessions", schema=SCHEMA)
    op.drop_column("access_sessions", "sid", schema=SCHEMA)
