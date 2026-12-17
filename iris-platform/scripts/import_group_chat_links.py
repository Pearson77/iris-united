"""Импорт ссылок на чаты MAX в учебные группы (`users.study_groups.max_chat_link`).

На входе XLSX из двух столбцов: шифр группы и ссылка-приглашение вида
`https://max.ru/join/...`. Строку заголовка распознавать не нужно — берутся только
строки, во втором столбце которых стоит http(s)-адрес.

Группа ищется по нормализованному названию — теми же правилами, что и в
`bind_chats_to_groups.py`: снимаются кавычки и пробелы, всё приводится к верхнему
регистру, разные тире сводятся к дефису, латинские двойники кириллических букв
(`A`, `E`, `O`, `C`…) — к кириллице. Нормализация одинакова для обеих сторон, поэтому
совпадений «из воздуха» она не создаёт.

Что скрипт **не** делает:

* не создаёт учебные группы — шифр без группы попадает в отчёт;
* не затирает ссылку пустым значением: пустая ячейка — это «не знаю», а не «убрать»;
* не гадает при неоднозначности: если под один шифр подходит несколько групп или
  один шифр встречается в файле дважды с разными ссылками, случай пропускается.

    python scripts/import_group_chat_links.py "ИПТИП чаты в МАХ.xlsx" --users-url ...
    python scripts/import_group_chat_links.py "ИПТИП чаты в МАХ.xlsx" --users-url ... --apply

По умолчанию — dry-run: скрипт показывает план и ничего не пишет.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field

import asyncpg
from openpyxl import load_workbook


def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    return "postgresql://" + rest if "+" in scheme else url


# ---------------------------------------------------------------------------
# Нормализация названия (правила те же, что в bind_chats_to_groups.py)

_QUOTES = "'\"`«»„“”‘’‚‹›"
_LOOKALIKES = str.maketrans(
    {
        "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К", "M": "М",
        "O": "О", "P": "Р", "T": "Т", "X": "Х", "Y": "У", "I": "І",
    }
)
_DASHES = re.compile(r"[‐-―−]")
_SPACES = re.compile(r"\s+")


def normalize_title(value: str) -> str:
    """Ключ сравнения: «'ЭЛБО-02-26 '» и «ЭЛБО – 02 – 26» дают одно и то же."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _DASHES.sub("-", text)
    text = text.strip().strip(_QUOTES).strip()
    text = text.upper().translate(_LOOKALIKES)
    text = _SPACES.sub(" ", text)
    text = re.sub(r"\s*-\s*", "-", text)
    return text.replace(" ", "")


# ---------------------------------------------------------------------------


@dataclass
class Row:
    """Строка файла: что в ней написано и где она лежит."""

    number: int
    title: str
    link: str


@dataclass
class Group:
    id: int
    title: str
    chat_link: str


@dataclass
class Plan:
    """Что скрипт сделает и почему остальное осталось за бортом."""

    updates: list[tuple[Row, Group]] = field(default_factory=list)
    unchanged: list[tuple[Row, Group]] = field(default_factory=list)
    no_group: list[Row] = field(default_factory=list)
    ambiguous: list[tuple[Row, list[Group]]] = field(default_factory=list)
    conflicting: list[tuple[str, list[Row]]] = field(default_factory=list)


def read_rows(path: str) -> list[Row]:
    """Пары «шифр группы — ссылка» из первого листа книги.

    Заголовок и пояснительные строки отсеиваются сами: без http(s)-адреса во
    втором столбце строка не считается данными.
    """
    workbook = load_workbook(path, read_only=True, data_only=True)
    worksheet = workbook.active
    rows: list[Row] = []
    for number, values in enumerate(worksheet.iter_rows(values_only=True), start=1):
        cells = [str(value or "").strip() for value in values[:2]]
        if len(cells) < 2:
            continue
        title, link = cells
        if not title or not link.startswith(("http://", "https://")):
            continue
        rows.append(Row(number=number, title=title, link=link))
    workbook.close()
    return rows


async def load_groups(conn: asyncpg.Connection) -> list[Group]:
    records = await conn.fetch(
        "SELECT id, title, max_chat_link FROM users.study_groups ORDER BY id"
    )
    return [
        Group(id=r["id"], title=r["title"] or "", chat_link=r["max_chat_link"] or "")
        for r in records
    ]


def build_plan(rows: list[Row], groups: list[Group]) -> Plan:
    plan = Plan()

    by_key: dict[str, list[Group]] = {}
    for group in groups:
        key = normalize_title(group.title)
        if key:
            by_key.setdefault(key, []).append(group)

    # Один шифр в файле дважды: одинаковые ссылки — просто дубль строки, разные —
    # спор, который решать не нам.
    rows_by_key: dict[str, list[Row]] = {}
    for row in rows:
        rows_by_key.setdefault(normalize_title(row.title), []).append(row)

    for key, same in rows_by_key.items():
        if len({row.link for row in same}) > 1:
            plan.conflicting.append((same[0].title, same))
            continue
        row = same[0]
        matches = by_key.get(key, [])
        if not matches:
            plan.no_group.append(row)
            continue
        if len(matches) > 1:
            plan.ambiguous.append((row, matches))
            continue
        group = matches[0]
        if group.chat_link == row.link:
            plan.unchanged.append((row, group))
        else:
            plan.updates.append((row, group))

    plan.updates.sort(key=lambda item: item[1].title)
    return plan


def print_plan(plan: Plan, *, apply: bool) -> None:
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"\n[{mode}] Ссылок к записи: {len(plan.updates)}")
    for row, group in plan.updates:
        was = f"  (была: {group.chat_link})" if group.chat_link else ""
        print(f"  группа #{group.id} {group.title} <- {row.link}{was}")

    if plan.unchanged:
        print(f"\nУже стоит та же ссылка (пропущено): {len(plan.unchanged)}")

    if plan.no_group:
        print(f"\nГруппа не найдена по шифру: {len(plan.no_group)}")
        for row in plan.no_group:
            print(f"  строка {row.number}: «{row.title}»")

    if plan.ambiguous:
        print(f"\nПод шифр подходит несколько групп (пропущено): {len(plan.ambiguous)}")
        for row, groups in plan.ambiguous:
            names = ", ".join(f"#{g.id} {g.title}" for g in groups)
            print(f"  строка {row.number}: «{row.title}» -> {names}")

    if plan.conflicting:
        print(f"\nОдин шифр с разными ссылками (пропущено): {len(plan.conflicting)}")
        for title, same in plan.conflicting:
            places = ", ".join(f"строка {row.number}" for row in same)
            print(f"  «{title}»: {places}")


async def apply_plan(conn: asyncpg.Connection, plan: Plan) -> int:
    if not plan.updates:
        return 0
    await conn.executemany(
        """
        UPDATE users.study_groups
        SET max_chat_link = $2, updated_at = now()
        WHERE id = $1
        """,
        [(group.id, row.link) for row, group in plan.updates],
    )
    return len(plan.updates)


async def run(path: str, users_dsn: str, *, apply: bool) -> None:
    rows = read_rows(path)
    if not rows:
        raise ValueError(
            "В файле не нашлось ни одной строки вида «шифр группы | ссылка»"
        )

    conn = await asyncpg.connect(_asyncpg_dsn(users_dsn))
    try:
        groups = await load_groups(conn)
        print(f"Строк в файле: {len(rows)}; учебных групп: {len(groups)}")

        plan = build_plan(rows, groups)
        print_plan(plan, apply=apply)

        if not apply:
            print("\nDry-run: ничего не записано. Повторите с --apply, чтобы применить.")
            return

        tx = conn.transaction()
        await tx.start()
        try:
            written = await apply_plan(conn, plan)
            await tx.commit()
        except Exception:
            await tx.rollback()
            raise
        print(f"\nГотово: ссылок записано — {written}.")
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("file", help="XLSX со столбцами «шифр группы» и «ссылка»")
    parser.add_argument(
        "--users-url",
        default=os.environ.get("USERS_DATABASE_URL", os.environ.get("DATABASE_URL", "")),
        help="DSN базы users-service (схема users). По умолчанию USERS_DATABASE_URL или DATABASE_URL",
    )
    parser.add_argument(
        "--apply", action="store_true", help="записать изменения (по умолчанию dry-run)"
    )
    args = parser.parse_args()

    if not args.users_url:
        parser.error("нужен --users-url (или переменная USERS_DATABASE_URL / DATABASE_URL)")

    try:
        asyncio.run(run(args.file, args.users_url, apply=args.apply))
    except Exception as exc:  # noqa: BLE001
        print(f"Импорт не выполнен: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
