"""remember the chosen brand colour scheme per user

Ребрендинг ИРИС сделал акцент фиолетовым и оставил прежнюю зелёную гамму как
альтернативу. Сам выбор дублируется в localStorage (он же закрывает первый кадр
до загрузки профиля), но без серверного хранения человек получал бы фиолетовый
заново на каждом новом устройстве.

Колонка nullable=False с server_default='': пустая строка означает «не выбрано»,
поэтому все существующие профили получают дефолт портала без backfill.

Revision ID: 0013_profile_ui_scheme
Revises: 0012_session_client_info
Create Date: 2026-08-08

"""

from alembic import op
import sqlalchemy as sa

revision = "0013_profile_ui_scheme"
down_revision = "0012_session_client_info"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column("ui_scheme", sa.String(16), nullable=False, server_default=""),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("profiles", "ui_scheme", schema=SCHEMA)
