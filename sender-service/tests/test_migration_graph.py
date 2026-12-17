from pathlib import Path

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[1]


def _scripts() -> ScriptDirectory:
    config = Config(ROOT / "alembic.ini")
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return ScriptDirectory.from_config(config)


def test_deployed_duplicate_rows_revision_is_in_migration_graph() -> None:
    revision = _scripts().get_revision("20260826_duplicate_rows")

    assert revision is not None
    assert revision.down_revision == "20260824_recipient_vars"


def test_broadcast_log_target_bigint_is_in_migration_graph() -> None:
    revision = _scripts().get_revision("20260829_log_target_bigint")

    assert revision is not None
    assert revision.down_revision == "20260828_dialog_identity"


def test_broadcast_excel_row_number_is_in_migration_graph() -> None:
    revision = _scripts().get_revision("20260830_row_number")

    assert revision is not None
    assert revision.down_revision == "20260829_log_target_bigint"


def test_button_response_name_is_in_migration_graph() -> None:
    revision = _scripts().get_revision("20260903_button_response_name")

    assert revision is not None
    assert revision.down_revision == "20260830_row_number"


def test_telegram_group_chats_is_in_migration_graph() -> None:
    """Ревизия уже применена на проде 09.09.2026 — без файла выкат не найдёт её в графе."""
    revision = _scripts().get_revision("20260909_telegram_group_chats")

    assert revision is not None
    assert revision.down_revision == "20260903_button_response_name"


def test_email_channel_is_the_single_head() -> None:
    scripts = _scripts()

    revision = scripts.get_revision("20261008_entrants")

    assert revision is not None
    assert revision.down_revision == "20260909_telegram_group_chats"
    email = scripts.get_revision("20261014_email_channel")
    assert email is not None
    assert email.down_revision == "20261008_entrants"
    groups = scripts.get_revision("20261014_group_multichannel")
    assert groups.down_revision == "20261014_email_channel"
    sent = scripts.get_revision("20261014_email_sent_groups")
    assert sent.down_revision == "20261014_group_multichannel"
    survey = scripts.get_revision("20261020_broadcast_survey_points")
    assert survey.down_revision == "20261014_email_sent_groups"
    quota = scripts.get_revision("20261020_email_daily_quota")
    assert quota.down_revision == "20261020_broadcast_survey_points"
    routing = scripts.get_revision("20261020_email_alias_routing")
    assert routing.down_revision == "20261020_email_daily_quota"
    assert scripts.get_revision("20261022_callback_replies").down_revision == "20261020_email_alias_routing"
    assert scripts.get_revision("20261022_unique_survey_votes").down_revision == "20261022_callback_replies"
    assert scripts.get_revision("20261022_birthday_queue").down_revision == "20261022_unique_survey_votes"
    assert scripts.get_current_head() == "20261022_birthday_queue"


def test_broadcast_log_target_migration_uses_bigint(monkeypatch) -> None:
    revision = _scripts().get_revision("20260829_log_target_bigint")
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    monkeypatch.setattr(
        revision.module.op,
        "alter_column",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    revision.module.upgrade()

    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ("broadcast_log", "target_id")
    assert kwargs["schema"] == "sender"
    assert isinstance(kwargs["existing_type"], sa.Integer)
    assert isinstance(kwargs["type_"], sa.BigInteger)
    assert kwargs["postgresql_using"] == "target_id::bigint"


class _FakeDialect:
    name = "postgresql"


class _FakeBind:
    dialect = _FakeDialect()


def _row_number_module():
    return _scripts().get_revision("20260830_row_number").module


def _record_ddl(monkeypatch, module) -> dict[str, list]:
    calls: dict[str, list] = {"add_column": [], "drop_constraint": [], "create_index": []}
    monkeypatch.setattr(module.op, "get_bind", lambda: _FakeBind())
    for name in calls:
        monkeypatch.setattr(
            module.op,
            name,
            lambda *args, _name=name, **kwargs: calls[_name].append((args, kwargs)),
        )
    return calls


def test_row_number_upgrade_skips_objects_the_database_already_has(monkeypatch) -> None:
    """Выкат sender-service ждёт успешного `migrate`: повтор не должен его ронять.

    История этой базы уже теряла файл миграции (`20260826_duplicate_rows`), так
    что столбцы и индексы могли появиться помимо ревизии. Безусловный DDL на
    такой базе останавливает контейнер миграций, а с ним и весь сервис.
    """
    module = _row_number_module()
    calls = _record_ddl(monkeypatch, module)
    monkeypatch.setattr(module, "sa", _AlreadyThere(module.sa))

    module.upgrade()

    assert calls == {"add_column": [], "drop_constraint": [], "create_index": []}


def test_row_number_upgrade_creates_what_is_missing(monkeypatch) -> None:
    module = _row_number_module()
    calls = _record_ddl(monkeypatch, module)
    monkeypatch.setattr(module, "sa", _NothingThere(module.sa))

    module.upgrade()

    assert [args[0] for args, _ in calls["add_column"]] == [
        "broadcast_targets",
        "broadcast_delivery_plan",
        "broadcast_log",
    ]
    assert [args[0] for args, _ in calls["create_index"]] == [
        "uq_broadcast_target_no_row",
        "uq_broadcast_target_with_row",
    ]
    assert [args[0] for args, _ in calls["drop_constraint"]] == ["uq_broadcast_target"]


def _button_response_name_module():
    return _scripts().get_revision("20260903_button_response_name").module


def test_button_response_name_upgrade_skips_a_column_the_database_has(
    monkeypatch,
) -> None:
    """Повторный прогон не должен ронять контейнер миграций (см. row_number)."""
    module = _button_response_name_module()
    calls = _record_ddl(monkeypatch, module)
    monkeypatch.setattr(module.op, "execute", lambda *a, **k: None)
    monkeypatch.setattr(module, "sa", _ColumnPresent(module.sa, True))

    module.upgrade()

    assert calls["add_column"] == []


def test_button_response_name_upgrade_adds_the_missing_column(monkeypatch) -> None:
    module = _button_response_name_module()
    calls = _record_ddl(monkeypatch, module)
    backfills: list[str] = []
    monkeypatch.setattr(module.op, "execute", lambda sql: backfills.append(str(sql)))
    monkeypatch.setattr(module, "sa", _ColumnPresent(module.sa, False))

    module.upgrade()

    assert [args[0] for args, _ in calls["add_column"]] == [
        "broadcast_button_responses"
    ]
    # Старые строки берут имя оттуда же, откуда его до сих пор доставало чтение:
    # из плана доставки и из локальной таблицы сотрудников.
    assert len(backfills) == 2
    assert "broadcast_delivery_plan" in backfills[0]
    assert "employees" in backfills[1]


class _ColumnsInspector:
    def __init__(self, present: bool) -> None:
        self._present = present

    def get_columns(self, table, schema=None):
        return [{"name": "recipient_name"}] if self._present else []


class _ColumnsSaProxy:
    def __init__(self, sa_module, present: bool) -> None:
        self._sa = sa_module
        self._present = present

    def __getattr__(self, name):
        return getattr(self._sa, name)

    def inspect(self, _bind):
        return _ColumnsInspector(self._present)


def _ColumnPresent(sa_module, present: bool) -> _ColumnsSaProxy:
    return _ColumnsSaProxy(sa_module, present)


class _FakeInspector:
    def __init__(self, present: bool) -> None:
        self._present = present

    def get_columns(self, table, schema=None):
        return [{"name": "source_row_number"}] if self._present else []

    def get_unique_constraints(self, table, schema=None):
        # Полностью применённое состояние — старое ограничение уже снято;
        # нетронутая база всё ещё держит его.
        return [] if self._present else [{"name": "uq_broadcast_target"}]

    def get_indexes(self, table, schema=None):
        if not self._present:
            return []
        return [
            {"name": "uq_broadcast_target_no_row"},
            {"name": "uq_broadcast_target_with_row"},
        ]


class _SaProxy:
    """Подменяет только `inspect`, оставляя остальной SQLAlchemy на месте."""

    def __init__(self, sa_module, present: bool) -> None:
        self._sa = sa_module
        self._present = present

    def __getattr__(self, name):
        return getattr(self._sa, name)

    def inspect(self, _bind):
        return _FakeInspector(self._present)


def _AlreadyThere(sa_module) -> _SaProxy:
    return _SaProxy(sa_module, True)


def _NothingThere(sa_module) -> _SaProxy:
    return _SaProxy(sa_module, False)
