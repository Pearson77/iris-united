"""Заявка на обмен баллов «Инициативного студента» на приз.

Студент выбирает приз из каталога и количество. Баллы при подаче
резервируются в proactive-students, при «Выполнено» — списываются (приз
выдан), при отмене или отзыве — возвращаются. Рассматривает заявку тот, кто
выдаёт призы.
"""

from __future__ import annotations

from src.request_types.base import Field, RequestType

PERM_PROACTIVE_VIEW_OWN = "proactive.view.own"
PERM_PROACTIVE_ISSUE = "proactive.prizes.issue.global"
PERM_PROACTIVE_MANAGE = "proactive.manage.global"

PRIZE_EXCHANGE = RequestType(
    code="prize_exchange",
    title="Обмен баллов на приз",
    description=(
        "Баллы «Инициативного студента» в обмен на раздаточную продукцию "
        "института. Баллы резервируются сразу и списываются, когда приз выдан."
    ),
    title_label="Приз",
    fields=(
        Field(
            code="prize_id",
            title="Приз",
            kind="prize",
            required=True,
            options_url="/api/proactive/prizes",
            display_key="prize_title",
        ),
        Field(
            code="quantity",
            title="Количество",
            kind="number",
            required=True,
            min_value=1,
            max_value=10,
        ),
    ),
    computed_fields=(
        Field(code="points", title="Стоимость, баллов", kind="number", required=False),
    ),
    result_label="",
    auto_title=True,
    reserves_points=True,
    create_permission=PERM_PROACTIVE_VIEW_OWN,
    manage_permissions=frozenset({PERM_PROACTIVE_ISSUE, PERM_PROACTIVE_MANAGE}),
    done_note="Баллы списаны — приз можно забрать.",
    cancelled_note="Зарезервированные баллы вернулись на ваш счёт.",
)
