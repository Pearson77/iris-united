"""Заявки на регистрацию студентов, не найденных в базе.

Не всех студентов (прежде всего магистров) успевают завести в users-service к моменту
запуска бота, поэтому поиск по ФИО у них промахивается. Раньше это был тупик: человек
получал «профиль не найден» и мог только вызвать администратора командой, которая не
несла ни ФИО, ни группы. Теперь промах создаёт заявку, и администратор видит всё, что
человек о себе сказал.

Таблица живёт в схеме `sender`, а не рядом с профилями: заявку заводит разговор в
мессенджере, а закрытие требует ответить собеседнику и запустить опрос -- это умеет
только этот сервис. Профиля в момент подачи ещё нет, поэтому связи по значению:
`profile_id` и `study_group_id` указывают в чужую базу, внешнего ключа между
сервисами быть не может.

Частичный UNIQUE даёт «не более одной открытой заявки на аккаунт мессенджера» на
уровне БД, а не на уровне ревью: два сообщения подряд иначе создали бы две. Закрытых
заявок у человека может быть сколько угодно -- отклонённую подают заново.

Revision ID: 20260827_registration_requests
Revises: 20260826_duplicate_rows
Create Date: 2026-08-27

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "20260827_registration_requests"
down_revision = "20260826_duplicate_rows"
branch_labels = None
depends_on = None

SCHEMA = "sender"


def upgrade() -> None:
    op.create_table(
        "registration_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("channel", sa.String(20), nullable=False, server_default="max"),
        sa.Column("messenger_user_id", sa.BigInteger(), nullable=False),
        sa.Column("messenger_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("claimed_full_name", sa.String(512), nullable=False),
        sa.Column("surname", sa.String(255), nullable=False, server_default=""),
        sa.Column("first_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("patronymic", sa.String(255), nullable=False, server_default=""),
        sa.Column("group_query", sa.String(255), nullable=False, server_default=""),
        sa.Column("study_group_id", sa.Integer(), nullable=True),
        sa.Column(
            "study_group_title", sa.String(255), nullable=False, server_default=""
        ),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by_id", sa.Integer(), nullable=True),
        sa.Column("decided_by_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("reject_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("profile_id", sa.Integer(), nullable=True),
        sa.Column("resolution", sa.String(20), nullable=False, server_default=""),
        sa.Column(
            "approved_full_name", sa.String(512), nullable=False, server_default=""
        ),
        sa.Column("approved_study_group_id", sa.Integer(), nullable=True),
        sa.Column(
            "approved_study_group_title",
            sa.String(255),
            nullable=False,
            server_default="",
        ),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notify_error", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_registration_requests_active",
        "registration_requests",
        ["channel", "messenger_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        sqlite_where=sa.text("status = 'pending'"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_registration_requests_status_created",
        "registration_requests",
        ["status", "created_at", "id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_registration_requests_messenger",
        "registration_requests",
        ["channel", "messenger_user_id", "id"],
        schema=SCHEMA,
    )
    op.create_index(
        "ix_registration_requests_profile_id",
        "registration_requests",
        ["profile_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_registration_requests_profile_id",
        table_name="registration_requests",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_registration_requests_messenger",
        table_name="registration_requests",
        schema=SCHEMA,
    )
    op.drop_index(
        "ix_registration_requests_status_created",
        table_name="registration_requests",
        schema=SCHEMA,
    )
    op.drop_index(
        "uq_registration_requests_active",
        table_name="registration_requests",
        schema=SCHEMA,
    )
    op.drop_table("registration_requests", schema=SCHEMA)
