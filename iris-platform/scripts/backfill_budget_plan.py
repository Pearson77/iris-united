
from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path


# priem-service клонируется рядом с iris-platform (см. README).
SRC = Path(__file__).resolve().parents[2] / "priem-service" / "src"
sys.path.insert(0, str(SRC))

from application.services.mirea_program_matching import (  # noqa: E402
    budget_plan_for_programs,
    matched_programs_for_source,
)
from infrastructure.clients.mirea_client import MireaClient  # noqa: E402
from infrastructure.database.connection import database_kind, session_scope  # noqa: E402
from infrastructure.parsers.source_parser import GENERAL_API_PREFIX  # noqa: E402
from infrastructure.repositories.snapshot_repository import _decode, _encode  # noqa: E402
from infrastructure.repositories.source_repository import SourceRepository  # noqa: E402


def _fetch_general_programs(client: MireaClient) -> list[dict[str, object]]:
    payload = client.fetch(GENERAL_API_PREFIX).raw_json
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def _plan_by_source(programs: list[dict[str, object]]) -> dict[str, int]:
    plans: dict[str, int] = {}
    for source in SourceRepository().list():
        matched = matched_programs_for_source(source, programs)
        if not matched:
            print(f"  skip  {source.name!r}: не сматчилось в общем API")
            continue
        new_plan = budget_plan_for_programs(matched)
        if new_plan is None:
            print(f"  skip  {source.name!r}: нет бюджетных конкурсов")
            continue
        plans[source.id] = new_plan
    return plans


def backfill(apply: bool) -> int:
    """Заполняет недостающие данные."""
    client = MireaClient()
    programs = _fetch_general_programs(client)
    if not programs:
        print("Общий API вернул пустой список программ — нечего пересчитывать.")
        return 1

    print(f"База: {database_kind()}; программ в общем API: {len(programs)}")
    plans = _plan_by_source(programs)
    if not plans:
        print("Ни один источник не сматчился — обновлять нечего.")
        return 1

    updated_rows = 0
    # source_id -> {old_plan_value: rows_with_that_value} среди изменяемых строк.
    summary: dict[str, dict[object, int]] = {}
    with session_scope() as conn:
        rows = conn.execute(
            "SELECT id, direction_source_id, payload_json FROM snapshots ORDER BY id"
        ).fetchall()
        for row in rows:
            source_id = row["direction_source_id"]
            if source_id not in plans:
                continue
            new_plan = plans[source_id]
            snapshot = _decode(row["payload_json"])
            if snapshot.plan == new_plan:
                continue
            olds = summary.setdefault(source_id, {})
            olds[snapshot.plan] = olds.get(snapshot.plan, 0) + 1
            updated_rows += 1
            # В dry-run UPDATE не выполняется — session_scope закоммитит пустую
            # транзакцию (без изменений). Писать начинаем только при --apply.
            if apply:
                fixed = dataclasses.replace(snapshot, plan=new_plan)
                conn.execute(
                    "UPDATE snapshots SET payload_json = ? WHERE id = ?",
                    (_encode(fixed), row["id"]),
                )

    names = {source.id: source.name for source in SourceRepository().list()}
    print("\nСводка (source: старые plan{кол-во строк} -> новый plan):")
    for source_id, plan in sorted(
        plans.items(), key=lambda item: names.get(item[0], item[0])
    ):
        olds = summary.get(source_id, {})
        if not olds:
            print(f"  {names.get(source_id, source_id)!r}: уже {plan} (без изменений)")
            continue
        olds_str = ", ".join(
            f"{value}{{{count}}}"
            for value, count in sorted(
                olds.items(), key=lambda kv: (kv[0] is None, kv[0])
            )
        )
        print(f"  {names.get(source_id, source_id)!r}: {olds_str} -> {plan}")

    verb = "обновлено" if apply else "будет обновлено (dry-run)"
    print(f"\nИтого {verb} строк снапшотов: {updated_rows}")
    if not apply:
        print("Это dry-run. Перезапустите с --apply, чтобы записать изменения.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="записать пересчитанный plan в snapshots (по умолчанию dry-run)",
    )
    args = parser.parse_args()
    return backfill(apply=args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
