from __future__ import annotations

from collections import defaultdict
from datetime import date

from .metrics import compare_with_baselines
from .models import HistoricalBaseline, MetricComparison


# исключены из сравнения — они не сопоставимы год к году. «Подлинник и 1/2 приорит» —
# это consent_priority_1/2_count (согласие&приоритет): в текущих данных МИРЭА
# «подлинник» = «согласие» (accepted), поэтому подтверждено воспроизведением всех
# эталонных дельт. См. также ежедневную таблицу, где то же поле называется
# «Согласие и 1/2».
METRIC_KEYS: tuple[str, ...] = (
    "total_applications",
    "priority_1_count",
    "priority_2_count",
    "consent_count",
    "consent_priority_1_count",
    "consent_priority_2_count",
)

# Платное сравнение показывает тот же набор метрик, что и бюджетное (эталон изобр. 4):
# «Всего заявлений / 1 / 2 приоритет / С согласием / Подлинник и 1 / Подлинник и 2».
# Отличается только число сравниваемых лет (у платки baseline есть лишь за 2025).
PAID_METRIC_KEYS: tuple[str, ...] = METRIC_KEYS


METRIC_LABELS: dict[str, str] = {
    "total_applications": "ВСЕГО с квотами и целевиками",
    "plan": "Бюджетных мест",
    "priority_1_count": "Приоритет 1",
    "priority_2_count": "Приоритет 2",
    "consent_count": "С согласием",
    # В сравнении с прошлыми годами это поле подписывается «Подлинник и N приоритет»
    # (эталон изобр. 2/4); в ежедневной таблице то же поле — «Согласие и N приоритет».
    "consent_priority_1_count": "Подлинник и 1 приоритет",
    "consent_priority_2_count": "Подлинник и 2 приоритет",
    "original_priority_1_count": "Оригиналы по П1",
    "original_priority_2_count": "Оригиналы по П2",
    "target_plan": "Целевых мест",
    "target_applications": "Заявлений на целевое",
}

# Подписи платкового сравнения: тот же набор из шести метрик, что и в бюджетном,
# с платковой семантикой заголовка «всего» ("ВСЕГО заявлений на платное").
PAID_METRIC_LABELS: dict[str, str] = {
    "total_applications": "ВСЕГО заявлений на платное",
    "priority_1_count": "Приоритет 1",
    "priority_2_count": "Приоритет 2",
    "consent_count": "С согласием",
    "consent_priority_1_count": "Подлинник и 1 приоритет",
    "consent_priority_2_count": "Подлинник и 2 приоритет",
}


def metric_labels_for(admission_type: str) -> dict[str, str]:
    return PAID_METRIC_LABELS if admission_type == "paid" else METRIC_LABELS


def same_day_baseline_index(
    baselines: list[HistoricalBaseline],
    current_date: date,
    baseline_year: int,
    admission_type: str = "budget",
) -> dict[tuple[str, str], int]:
    index: dict[tuple[str, str], int] = {}
    for item in baselines:
        if (
            item.year == baseline_year
            and item.admission_type == admission_type
            and item.snapshot_date.month == current_date.month
            and item.snapshot_date.day == current_date.day
        ):
            index[(item.direction_name, item.metric_key)] = int(item.metric_value)
    return index


def build_historical_comparison(
    current_values: dict[str, int | None],
    baselines: list[HistoricalBaseline],
) -> dict[str, MetricComparison]:
    grouped: dict[str, dict[int, int | None]] = defaultdict(dict)
    for item in baselines:
        grouped[item.metric_key][item.year] = int(item.metric_value)

    result: dict[str, MetricComparison] = {}
    for metric_key, current_value in current_values.items():
        result[metric_key] = compare_with_baselines(
            metric_key, current_value, grouped.get(metric_key, {})
        )
    return result
