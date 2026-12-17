"""Ответы студентов на опрос поступивших.

После регистрации бот проводит поступившего по опросу (`src/resources/student_survey.py`),
и его ответы показываются на отдельной вкладке карточки студента. Строка — пара
«профиль + вопрос», UNIQUE по ней: повторный ответ на тот же вопрос переписывает
прежний, а не добавляет второй.

Текст вопроса в таблице не хранится: он живёт в каталоге, а копия здесь разъезжалась
бы с ним при каждой правке формулировки. Пропуск — `skipped=true` с пустым ответом:
без него «ещё не дошёл» и «не захотел отвечать» были бы неотличимы, и опрос
переспрашивал бы пропущенное при каждом возврате.

Revision ID: 0020_student_survey
Revises: 0019_student_curator_role
Create Date: 2026-08-22

"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0020_student_survey"
down_revision = "0019_student_curator_role"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.create_table(
        "profile_survey_answers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "profile_id",
            sa.Integer(),
            sa.ForeignKey(f"{SCHEMA}.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question_id", sa.String(32), nullable=False),
        sa.Column(
            "option_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")
        ),
        sa.Column("text_answer", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "skipped", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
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
        sa.UniqueConstraint(
            "profile_id", "question_id", name="uq_profile_survey_answers_profile_q"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_profile_survey_answers_profile_id",
        "profile_survey_answers",
        ["profile_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_profile_survey_answers_profile_id",
        table_name="profile_survey_answers",
        schema=SCHEMA,
    )
    op.drop_table("profile_survey_answers", schema=SCHEMA)
