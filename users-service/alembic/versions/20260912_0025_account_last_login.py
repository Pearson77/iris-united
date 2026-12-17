"""Последний заход на сайт у учётной записи.

Администратору нужно видеть, кто из сотрудников и студентов вообще заходил в
портал: без этого непонятно, дошли ли до человека выданные права и ссылка
регистрации. Поле хранится у учётной записи, а не считается по
`refresh_sessions`: истёкшие сессии подчищает `session_cleanup`, и после уборки
дата захода пропала бы вместе с ними.

Заполняется для тех, у кого сейчас есть живая сессия: `MAX(last_seen_at)` по
её записям — это и есть последний заход. У остальных остаётся NULL («нет
данных»), пока человек не войдёт снова.
"""

from alembic import op
import sqlalchemy as sa

revision = "0025_account_last_login"
down_revision = "0024_curator_unit_scope"
branch_labels = None
depends_on = None

SCHEMA = "users"


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    op.execute(
        f"""
        UPDATE {SCHEMA}.accounts AS a
           SET last_login_at = s.last_seen_at
          FROM (
                SELECT account_id, MAX(last_seen_at) AS last_seen_at
                  FROM {SCHEMA}.refresh_sessions
                 WHERE last_seen_at IS NOT NULL
              GROUP BY account_id
               ) AS s
         WHERE s.account_id = a.id
        """
    )


def downgrade() -> None:
    op.drop_column("accounts", "last_login_at", schema=SCHEMA)
