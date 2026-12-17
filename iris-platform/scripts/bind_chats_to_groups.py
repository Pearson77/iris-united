"""Привязка чатов MAX к учебным группам по названию.

Чаты приходят из мессенджера с именем самой группы: либо ровно её шифр
(`ЭЛБО-02-22`), либо тот же шифр в кавычках (`'ЭЛБО-02-22'`, «ЭЛБО-02-22»,
"ЭЛБО-02-22"). Руками такую связь проставляют по одному чату в интерфейсе — этот
скрипт делает то же самое разом, сопоставляя `sender.conversations.name` с
`users.study_groups.title`.

Сравниваются не сами строки, а их нормализованный вид: снимаются кавычки и
пробелы, всё приводится к верхнему регистру, разные тире сводятся к дефису, а
латинские двойники кириллических букв (`A`, `E`, `O`, `C`…) — к кириллице.
Нормализация одинакова для обеих сторон, поэтому она не создаёт совпадений «из
воздуха»: она лишь снимает разницу записи одного и того же шифра.

Что скрипт **не** делает:

* не создаёт учебные группы — чат с неизвестным именем просто попадает в отчёт;
* не трогает уже привязанные чаты (снять или переставить привязку — `--rebind`);
* не привязывает вслепую: если под одно имя подходит несколько групп или на одну
  группу претендует несколько чатов, скрипт пропускает такой случай. Одна группа
  = один чат — это ограничение уровня БД (`uq_conversations_study_group`), и
  выбирать из двух кандидатов скрипт не вправе.

    python scripts/bind_chats_to_groups.py --sender-url ... --users-url ...
    python scripts/bind_chats_to_groups.py --sender-url ... --users-url ... --apply

Базы две: `sender.conversations` живёт в базе sender-service, `users.study_groups`
— в базе users-service. Если схемы лежат в одной базе, `--users-url` можно не
задавать: скрипт возьмёт то же соединение.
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


def _asyncpg_dsn(url: str) -> str:
    scheme, _, rest = url.partition("://")
    return "postgresql://" + rest if "+" in scheme else url


# ---------------------------------------------------------------------------
# Нормализация названия

# Кавычки всех начертаний, которыми оборачивают имя чата.
_QUOTES = "'\"`«»„“”‘’‚‹›"
# Латиница, неотличимая на вид от кириллицы: имя чата набирают руками, и один
# латинский символ в шифре иначе рвёт совпадение без всякого следа в отчёте.
_LOOKALIKES = str.maketrans(
    {
        "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К", "M": "М",
        "O": "О", "P": "Р", "T": "Т", "X": "Х", "Y": "У", "I": "І",
    }
)
# U+2010…U+2015 — дефисы и тире всех длин, U+2212 — математический минус.
_DASHES = re.compile(r"[‐-―−]")
_SPACES = re.compile(r"\s+")


def normalize_title(value: str) -> str:
    """Ключ сравнения: «'ЭЛБО-02-22 '» и «ЭЛБО – 02 – 22» дают одно и то же."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _DASHES.sub("-", text)
    text = text.strip().strip(_QUOTES).strip()
    text = text.upper().translate(_LOOKALIKES)
    # Пробелы вокруг дефиса — частая опечатка в имени чата, сам дефис значим.
    text = _SPACES.sub(" ", text)
    text = re.sub(r"\s*-\s*", "-", text)
    return text.replace(" ", "")


# ---------------------------------------------------------------------------


@dataclass
class Chat:
    id: int
    name: str
    title: str
    study_group_id: int | None
    study_group_title: str


@dataclass
class Group:
    id: int
    title: str


@dataclass
class Plan:
    """Что скрипт сделает и почему остальное осталось за бортом."""

    binds: list[tuple[Chat, Group, str]] = field(default_factory=list)
    already_bound: list[Chat] = field(default_factory=list)
    no_match: list[Chat] = field(default_factory=list)
    ambiguous_group: list[tuple[Chat, list[Group]]] = field(default_factory=list)
    contested_group: list[tuple[Group, list[Chat]]] = field(default_factory=list)
    taken_group: list[tuple[Chat, Group, Chat]] = field(default_factory=list)


async def load_chats(conn: asyncpg.Connection, schema: str) -> list[Chat]:
    rows = await conn.fetch(
        f"""
        SELECT id, name, title, study_group_id, study_group_title
        FROM {schema}.conversations
        ORDER BY id
        """
    )
    return [
        Chat(
            id=r["id"],
            name=r["name"] or "",
            title=r["title"] or "",
            study_group_id=r["study_group_id"],
            study_group_title=r["study_group_title"] or "",
        )
        for r in rows
    ]


async def load_groups(conn: asyncpg.Connection) -> list[Group]:
    rows = await conn.fetch("SELECT id, title FROM users.study_groups ORDER BY id")
    return [Group(id=r["id"], title=r["title"] or "") for r in rows]


def build_plan(chats: list[Chat], groups: list[Group], *, rebind: bool) -> Plan:
    plan = Plan()

    by_key: dict[str, list[Group]] = {}
    for group in groups:
        key = normalize_title(group.title)
        if key:
            by_key.setdefault(key, []).append(group)

    # Группы, уже занятые чатом: UNIQUE(study_group_id) не даст привязать вторую.
    occupied: dict[int, Chat] = {
        c.study_group_id: c for c in chats if c.study_group_id is not None
    }

    # Первый проход — кандидаты по каждому чату; второй разводит споры за группу.
    candidates: list[tuple[Chat, Group, str]] = []
    for chat in chats:
        if chat.study_group_id is not None and not rebind:
            plan.already_bound.append(chat)
            continue
        # Имя, данное чату у нас, важнее названия беседы в MAX: второе
        # переименовывают в мессенджере, и там оно бывает случайным.
        for source, value in (("name", chat.name), ("title", chat.title)):
            matches = by_key.get(normalize_title(value), [])
            if not matches:
                continue
            if len(matches) > 1:
                plan.ambiguous_group.append((chat, matches))
                break
            candidates.append((chat, matches[0], source))
            break
        else:
            plan.no_match.append(chat)

    claims: dict[int, list[tuple[Chat, Group, str]]] = {}
    for item in candidates:
        claims.setdefault(item[1].id, []).append(item)

    for group_id, items in claims.items():
        if len(items) > 1:
            plan.contested_group.append((items[0][1], [i[0] for i in items]))
            continue
        chat, group, source = items[0]
        holder = occupied.get(group_id)
        if holder is not None and holder.id != chat.id:
            plan.taken_group.append((chat, group, holder))
            continue
        if chat.study_group_id == group.id and chat.study_group_title == group.title:
            plan.already_bound.append(chat)
            continue
        plan.binds.append((chat, group, source))

    plan.binds.sort(key=lambda item: item[0].id)
    return plan


def print_plan(plan: Plan, *, apply: bool) -> None:
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"\n[{mode}] Привязок к учебным группам: {len(plan.binds)}")
    for chat, group, source in plan.binds:
        via = "" if source == "name" else "  (по названию беседы в MAX)"
        print(f"  чат #{chat.id} «{chat.name or chat.title}» -> группа #{group.id} {group.title}{via}")

    if plan.already_bound:
        print(f"\nУже привязаны (пропущено): {len(plan.already_bound)}")

    if plan.no_match:
        print(f"\nГруппа не найдена по имени: {len(plan.no_match)}")
        for chat in plan.no_match:
            print(f"  чат #{chat.id} «{chat.name or chat.title}»")

    if plan.ambiguous_group:
        print(f"\nПод имя подходит несколько групп (пропущено): {len(plan.ambiguous_group)}")
        for chat, groups in plan.ambiguous_group:
            names = ", ".join(f"#{g.id} {g.title}" for g in groups)
            print(f"  чат #{chat.id} «{chat.name or chat.title}» -> {names}")

    if plan.contested_group:
        print(f"\nНа одну группу претендует несколько чатов (пропущено): {len(plan.contested_group)}")
        for group, chats in plan.contested_group:
            names = ", ".join(f"#{c.id} «{c.name or c.title}»" for c in chats)
            print(f"  группа #{group.id} {group.title} <- {names}")

    if plan.taken_group:
        print(f"\nГруппа уже занята другим чатом (пропущено): {len(plan.taken_group)}")
        for chat, group, holder in plan.taken_group:
            print(
                f"  чат #{chat.id} «{chat.name or chat.title}» -> группа #{group.id} "
                f"{group.title}: занята чатом #{holder.id} «{holder.name or holder.title}»"
            )


async def apply_plan(conn: asyncpg.Connection, schema: str, plan: Plan) -> int:
    if not plan.binds:
        return 0
    await conn.executemany(
        f"""
        UPDATE {schema}.conversations
        SET study_group_id = $2, study_group_title = $3, updated_at = now()
        WHERE id = $1
        """,
        [(chat.id, group.id, group.title) for chat, group, _ in plan.binds],
    )
    return len(plan.binds)


async def run(
    sender_dsn: str,
    users_dsn: str,
    *,
    schema: str,
    apply: bool,
    rebind: bool,
) -> None:
    sender = await asyncpg.connect(_asyncpg_dsn(sender_dsn))
    users = (
        sender
        if _asyncpg_dsn(users_dsn) == _asyncpg_dsn(sender_dsn)
        else await asyncpg.connect(_asyncpg_dsn(users_dsn))
    )
    try:
        chats = await load_chats(sender, schema)
        groups = await load_groups(users)
        print(f"Чатов: {len(chats)}; учебных групп: {len(groups)}")

        plan = build_plan(chats, groups, rebind=rebind)
        print_plan(plan, apply=apply)

        if not apply:
            print("\nDry-run: ничего не записано. Повторите с --apply, чтобы применить.")
            return

        tx = sender.transaction()
        await tx.start()
        try:
            written = await apply_plan(sender, schema, plan)
            await tx.commit()
        except Exception:
            await tx.rollback()
            raise
        print(f"\nГотово: привязано чатов — {written}.")
        print(
            "Список чатов кэшируется в Redis (300 c). Чтобы увидеть привязки сразу, "
            "перезапустите sender-service или дождитесь истечения TTL."
        )
    finally:
        await sender.close()
        if users is not sender:
            await users.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--sender-url",
        default=os.environ.get("SENDER_DATABASE_URL", os.environ.get("DATABASE_URL", "")),
        help="DSN базы sender-service (схема sender). По умолчанию SENDER_DATABASE_URL или DATABASE_URL",
    )
    parser.add_argument(
        "--users-url",
        default=os.environ.get("USERS_DATABASE_URL", ""),
        help="DSN базы users-service (схема users). Если не задан — то же соединение, что и --sender-url",
    )
    parser.add_argument(
        "--schema", default="sender", help="схема с таблицей conversations (по умолчанию sender)"
    )
    parser.add_argument(
        "--rebind",
        action="store_true",
        help="пересматривать и уже привязанные чаты (по умолчанию они не трогаются)",
    )
    parser.add_argument(
        "--apply", action="store_true", help="записать изменения (по умолчанию dry-run)"
    )
    args = parser.parse_args()

    if not args.sender_url:
        parser.error("нужен --sender-url (или переменная SENDER_DATABASE_URL / DATABASE_URL)")
    users_url = args.users_url or args.sender_url
    if not args.users_url:
        print(
            "--users-url не задан: users.study_groups читается тем же соединением, "
            "что и sender.conversations."
        )

    try:
        asyncio.run(
            run(
                args.sender_url,
                users_url,
                schema=args.schema,
                apply=args.apply,
                rebind=args.rebind,
            )
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Привязка не выполнена: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
