from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app_logger import ROUTING_KEY_ACTIONS, AppLogger, set_app_logger
from application.services.sync_application_service import SyncApplicationService
from core.database import reset_database
from domain.models import DirectionSource
from infrastructure.clients.mirea_client import MireaClient, MireaClientError
from infrastructure.repositories.action_log_repository import ActionLogRepository
from infrastructure.repositories.snapshot_repository import (
    PaidSnapshotRepository,
    SnapshotRepository,
)
from infrastructure.repositories.source_repository import SourceRepository


class _FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload
        self.status = 200

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


class _FakePublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, dict]] = []

    def publish(self, routing_key, payload):
        self.messages.append((routing_key, payload))
        return True


class SyncServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

        self._publisher = _FakePublisher()
        set_app_logger(
            AppLogger("priem", "amqp://rabbitmq", publisher=self._publisher)
        )

    def tearDown(self) -> None:
        set_app_logger(None)

    def _action_messages(self) -> list[dict]:
        return [
            payload
            for routing_key, payload in self._publisher.messages
            if routing_key == ROUTING_KEY_ACTIONS
        ]

    def _service(self, *, client: MireaClient | None = None) -> SyncApplicationService:
        return SyncApplicationService(
            source_repository=SourceRepository(),
            snapshot_repository=SnapshotRepository(),
            action_log_repository=ActionLogRepository(),
            client=client,
        )

    def test_run_source_persists_aggregated_snapshot(self) -> None:
        source = DirectionSource(
            id="src-1",
            name="Test",
            slug="test",
            source_url="https://example.test",
            source_type="entrants_api",
            target_plan=4,
            target_applications=2,
        )
        SourceRepository().upsert(source)
        payload = {
            "data": [
                {
                    "plan": 20,
                    "updatedAt": "2026-06-27T12:00:00+03:00",
                    "entrants": [
                        {"id": "1", "priority": 1, "accepted": 1, "iHP": 1, "pc": 1},
                        {"id": "2", "priority": 2, "accepted": 0, "iHPO": 1},
                    ],
                }
            ]
        }
        service = self._service(
            client=MireaClient(opener=lambda request, timeout: _FakeResponse(payload))
        )
        result = service.run_source(
            "src-1",
            actor={
                "actor_type": "admin",
                "actor_id": 9,
                "actor_name": "Иванов Иван Иванович",
            },
        )
        self.assertEqual(
            {"snapshot", "paid_snapshot", "fetch"}, set(result["result"])
        )
        self.assertEqual(
            {"url": "https://example.test", "status_code": 200},
            {
                "url": result["result"]["fetch"]["url"],
                "status_code": result["result"]["fetch"]["status_code"],
            },
        )
        self.assertEqual(2, result["result"]["snapshot"].total_applications)
        self.assertEqual(20, result["result"]["snapshot"].plan)
        self.assertEqual(1, result["result"]["snapshot"].consent_priority_1_count)
        self.assertEqual(0, result["result"]["snapshot"].consent_priority_2_count)
        self.assertEqual(4, result["result"]["snapshot"].target_plan)
        self.assertEqual(2, result["result"]["snapshot"].target_applications)
        self.assertEqual(1, SnapshotRepository().count())
        self.assertEqual(1, len(self._action_messages()))
        self.assertEqual("admin", self._action_messages()[0]["actor_type"])
        self.assertEqual(9, self._action_messages()[0]["actor_id"])
        self.assertEqual(
            "Иванов Иван Иванович", self._action_messages()[0]["actor_name"]
        )
        latest_snapshot = SnapshotRepository().latest()
        self.assertIsNotNone(latest_snapshot)
        self.assertEqual(
            "2026-06-27T12:00:00+03:00", latest_snapshot.source_updated_at.isoformat()
        )
        status = service.status()
        self.assertEqual(
            latest_snapshot.captured_at.isoformat(), status["latest_snapshot_at"]
        )
        self.assertEqual(1, status["snapshot_count"])
        self.assertEqual("2026-06-27", latest_snapshot.snapshot_date.isoformat())

    def test_run_source_uses_updated_at_for_snapshot_date(self) -> None:
        source = DirectionSource(
            id="src-updated-at",
            name="UpdatedAt Test",
            slug="updated-at-test",
            source_url="https://example.test",
            source_type="entrants_api",
        )
        SourceRepository().upsert(source)
        payload = {
            "data": [
                {
                    "updatedAt": "2026-06-27T12:00:00+03:00",
                    "entrants": [{"id": "1", "priority": 1, "accepted": 1}],
                }
            ]
        }
        service = self._service(
            client=MireaClient(opener=lambda request, timeout: _FakeResponse(payload))
        )
        fixed_now = datetime(2026, 6, 28, 22, 30, tzinfo=timezone.utc)
        with patch(
            "application.services.sync_application_service.utcnow",
            return_value=fixed_now,
        ):
            result = service.run_source("src-updated-at")
        snapshot = result["result"]["snapshot"]
        self.assertEqual("2026-06-27", snapshot.snapshot_date.isoformat())

    def test_run_source_uses_app_timezone_for_snapshot_date(self) -> None:
        source = DirectionSource(
            id="src-tz",
            name="TZ Test",
            slug="tz-test",
            source_url="https://example.test",
            source_type="entrants_api",
        )
        SourceRepository().upsert(source)
        payload = {"data": [{"entrants": []}]}
        service = self._service(
            client=MireaClient(opener=lambda request, timeout: _FakeResponse(payload))
        )
        fixed_now = datetime(2026, 6, 27, 22, 30, tzinfo=timezone.utc)
        with patch(
            "application.services.sync_application_service.utcnow",
            return_value=fixed_now,
        ):
            result = service.run_source("src-tz")
        self.assertEqual(
            "2026-06-28", result["result"]["snapshot"].snapshot_date.isoformat()
        )

    def test_run_source_resolves_empty_link_by_source_name(self) -> None:
        source = DirectionSource(
            id="src-pi",
            name="Прикладная информатика",
            slug="pi",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=missing&edu_level=2",
            source_type="entrants_api",
            competition_id="missing",
        )
        SourceRepository().upsert(source)
        general_payload = [
            {
                "title": "Управление данными",
                "programSubjectTitle": "09.03.03 Прикладная информатика",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 28,
                        "applicationsCount": 100,
                        "compIds": ["budget-1"],
                    },
                    {
                        "compTypeId": "3",
                        "plan": 4,
                        "applicationsCount": 1,
                        "compIds": ["target-1"],
                    },
                ],
            }
        ]
        entrants_payload = {
            "data": [
                {
                    "plan": 28,
                    "updatedAt": "2026-06-30T10:20:00+03:00",
                    "entrants": [
                        {"id": "1", "priority": 1, "accepted": 1},
                        {"id": "2", "priority": 2, "accepted": 1},
                    ],
                }
            ]
        }

        def opener(request, timeout):
            url = request.full_url
            if "competitions_api?edu_level_id=2" in url:
                return _FakeResponse(general_payload)
            if "budget-1" in url:
                return _FakeResponse(entrants_payload)
            return _FakeResponse({"data": []})

        service = self._service(client=MireaClient(opener=opener))
        result = service.run_source("src-pi")
        snapshot = result["result"]["snapshot"]
        # "ВСЕГО с квотами и целевиками" берётся из общей страницы: сумма
        # applicationsCount по бюджетным конкурсам (100 общий + 1 целевое),
        # а не число строк общего конкурса (их было бы 2).
        self.assertEqual(101, snapshot.total_applications)
        # «Бюджетных мест» = сумма plan по бюджетным конкурсам с общей страницы:
        # общий конкурс 28 + целевое 4 = 32 (а не только план общего конкурса).
        self.assertEqual(32, snapshot.plan)
        self.assertEqual(1, snapshot.consent_priority_1_count)
        self.assertEqual(1, snapshot.consent_priority_2_count)
        self.assertEqual(4, snapshot.target_plan)
        self.assertEqual(1, snapshot.target_applications)
        self.assertEqual(
            "2026-06-30T10:20:00+03:00", snapshot.source_updated_at.isoformat()
        )

    def test_run_source_keeps_target_applications_zero_without_target_places(
        self,
    ) -> None:
        source = DirectionSource(
            id="src-design",
            name="Компьютерный дизайн",
            slug="computer-design",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=budget-1&edu_level=2",
            source_type="entrants_api",
            competition_id="budget-1",
        )
        SourceRepository().upsert(source)
        general_payload = [
            {
                "title": "Компьютерный дизайн",
                "programSubjectTitle": "09.03.03 Прикладная информатика",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 20,
                        "applicationsCount": 100,
                        "compIds": ["budget-1"],
                    },
                ],
            }
        ]
        entrants_payload = {
            "data": [
                {
                    "plan": 20,
                    "updatedAt": "2026-06-30T10:20:00+03:00",
                    "entrants": [
                        {"id": "1", "priority": 1, "accepted": 1, "pc": 1},
                        {"id": "2", "priority": 2, "accepted": 0, "ioi": 1},
                    ],
                }
            ]
        }

        def opener(request, timeout):
            url = request.full_url
            if "competitions_api?edu_level_id=2" in url:
                return _FakeResponse(general_payload)
            return _FakeResponse(entrants_payload)

        service = self._service(client=MireaClient(opener=opener))
        snapshot = service.run_source("src-design")["result"]["snapshot"]
        self.assertEqual(20, snapshot.plan)
        self.assertEqual(0, snapshot.target_plan)
        self.assertEqual(0, snapshot.target_applications)

    def test_run_source_budget_plan_sums_all_budget_competition_types(self) -> None:
        # «Бюджетных мест» = сумма plan общего конкурса (4) + особой квоты (2) +
        # целевого (3) + отдельной квоты (7). БВИ (1) и платные (6/5) исключены.
        source = DirectionSource(
            id="src-sum",
            name="Фуллстек разработка",
            slug="fullstack",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=budget-1&edu_level=2",
            source_type="entrants_api",
            competition_id="budget-1",
        )
        SourceRepository().upsert(source)
        general_payload = [
            {
                "title": "Фуллстек разработка",
                "programSubjectTitle": "09.03.01 Информатика",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 25,
                        "applicationsCount": 100,
                        "compIds": ["budget-1"],
                    },
                    {
                        "compTypeId": "1",
                        "plan": 25,
                        "applicationsCount": 9,
                        "compIds": ["bvi-1"],
                    },
                    {
                        "compTypeId": "2",
                        "plan": 3,
                        "applicationsCount": 6,
                        "compIds": ["quota-1"],
                    },
                    {
                        "compTypeId": "3",
                        "plan": 4,
                        "applicationsCount": 1,
                        "compIds": ["target-1"],
                    },
                    {
                        "compTypeId": "7",
                        "plan": 2,
                        "applicationsCount": 38,
                        "compIds": ["sep-1"],
                    },
                    {
                        "compTypeId": "6",
                        "plan": 65,
                        "applicationsCount": 316,
                        "compIds": ["paid-1"],
                    },
                    {
                        "compTypeId": "5",
                        "plan": 65,
                        "applicationsCount": 2,
                        "compIds": ["paid-bvi-1"],
                    },
                ],
            }
        ]
        entrants_payload = {
            "data": [
                {
                    "plan": 25,
                    "updatedAt": "2026-06-30T10:20:00+03:00",
                    "entrants": [{"id": "1", "priority": 1, "accepted": 1}],
                }
            ]
        }

        def opener(request, timeout):
            url = request.full_url
            if "competitions_api?edu_level_id=2" in url:
                return _FakeResponse(general_payload)
            if "budget-1" in url:
                return _FakeResponse(entrants_payload)
            return _FakeResponse({"data": []})

        service = self._service(client=MireaClient(opener=opener))
        snapshot = service.run_source("src-sum")["result"]["snapshot"]
        # 25 + 3 + 4 + 2 = 34 (БВИ 25 и платные 65/65 исключены)
        self.assertEqual(34, snapshot.plan)
        # Целевые места остаются отдельной колонкой (подмножество бюджетных).
        self.assertEqual(4, snapshot.target_plan)

    def test_run_source_budget_priorities_aggregate_across_competition_types(
        self,
    ) -> None:
        # Приоритеты/согласия бюджета считаются по ВСЕМ бюджетным конкурсам
        # {2,3,4,7} (общий + особая квота + целевое + отдельная квота), а не только
        # по общему конкурсу (4). БВИ (1) и платные (5/6) в подсчёт не входят.
        source = DirectionSource(
            id="src-agg",
            name="Фуллстек разработка",
            slug="fullstack",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=budget-1&edu_level=2",
            source_type="entrants_api",
            competition_id="budget-1",
        )
        SourceRepository().upsert(source)
        general_payload = [
            {
                "title": "Фуллстек разработка",
                "programSubjectTitle": "09.03.01 Информатика",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 25,
                        "applicationsCount": 100,
                        "compIds": ["budget-1"],
                    },
                    {
                        "compTypeId": "1",
                        "plan": 25,
                        "applicationsCount": 9,
                        "compIds": ["bvi-1"],
                    },
                    {
                        "compTypeId": "2",
                        "plan": 3,
                        "applicationsCount": 6,
                        "compIds": ["quota-1"],
                    },
                    {
                        "compTypeId": "3",
                        "plan": 4,
                        "applicationsCount": 1,
                        "compIds": ["target-1"],
                    },
                    {
                        "compTypeId": "7",
                        "plan": 2,
                        "applicationsCount": 38,
                        "compIds": ["sep-1"],
                    },
                    {
                        "compTypeId": "6",
                        "plan": 65,
                        "applicationsCount": 316,
                        "compIds": ["paid-1"],
                    },
                ],
            }
        ]
        entrants_by_comp = {
            # общий конкурс: П1 (с согласием) + П2 (без согласия)
            "budget-1": [
                {"id": "1", "priority": 1, "accepted": 1},
                {"id": "2", "priority": 2, "accepted": 0},
            ],
            # особая квота: П1 с согласием
            "quota-1": [{"id": "3", "priority": 1, "accepted": 1}],
            # целевое: П1 без согласия
            "target-1": [{"id": "4", "priority": 1, "accepted": 0}],
            # отдельная квота: П2 с согласием
            "sep-1": [{"id": "5", "priority": 2, "accepted": 1}],
            # БВИ (тип 1) — НЕ должно попасть в подсчёт
            "bvi-1": [{"id": "6", "priority": 1, "accepted": 1}],
        }

        def opener(request, timeout):
            url = request.full_url
            if "competitions_api?edu_level_id=2" in url:
                return _FakeResponse(general_payload)
            for comp_id, entrants in entrants_by_comp.items():
                if comp_id in url:
                    return _FakeResponse(
                        {
                            "data": [
                                {
                                    "updatedAt": "2026-06-30T10:20:00+03:00",
                                    "entrants": entrants,
                                }
                            ]
                        }
                    )
            return _FakeResponse({"data": []})

        service = self._service(client=MireaClient(opener=opener))
        snapshot = service.run_source("src-agg")["result"]["snapshot"]

        # П1 = budget(1) + quota(1) + target(1) = 3; П2 = budget(1) + sep(1) = 2.
        self.assertEqual(3, snapshot.priority_1_count)
        self.assertEqual(2, snapshot.priority_2_count)
        # Согласие и 1 = budget + quota = 2; Согласие и 2 = sep = 1.
        self.assertEqual(2, snapshot.consent_priority_1_count)
        self.assertEqual(1, snapshot.consent_priority_2_count)
        # ВСЕГО = сумма applicationsCount по {2,3,4,7} = 100+6+1+38 = 145.
        self.assertEqual(145, snapshot.total_applications)
        # Бюджетных мест = 25+3+4+2 = 34 (БВИ 25 и платные 65 исключены).
        self.assertEqual(34, snapshot.plan)

    def test_run_source_records_paid_snapshot(self) -> None:
        source = DirectionSource(
            id="src-paid",
            name="Квантовое программирование",
            slug="quantum",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=budget-1&edu_level=2",
            source_type="entrants_api",
            competition_id="budget-1",
        )
        SourceRepository().upsert(source)
        general_payload = [
            {
                "title": "Квантовое программирование",
                "programSubjectTitle": "09.03.02 Информационные системы и технологии",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 16,
                        "applicationsCount": 285,
                        "compIds": ["budget-1"],
                    },
                    {
                        "compTypeId": "6",
                        "plan": 65,
                        "applicationsCount": 118,
                        "compIds": ["paid-1"],
                    },
                    {
                        "compTypeId": "5",
                        "plan": 65,
                        "applicationsCount": 2,
                        "compIds": ["paid-bvi-1"],
                    },
                ],
            }
        ]
        budget_entrants_payload = {
            "data": [
                {
                    "plan": 16,
                    "updatedAt": "2026-06-30T10:20:00+03:00",
                    "entrants": [{"id": "1", "priority": 1, "accepted": 1}],
                }
            ]
        }
        paid_entrants_payload = {
            "data": [
                {
                    "plan": 65,
                    "updatedAt": "2026-06-30T11:40:00+03:00",
                    "entrants": [
                        {"id": "10", "priority": 1, "accepted": 1},
                        {"id": "11", "priority": 2, "accepted": 0},
                        {"id": "12", "priority": 2, "accepted": 1},
                    ],
                }
            ]
        }

        def opener(request, timeout):
            url = request.full_url
            if "competitions_api?edu_level_id=2" in url:
                return _FakeResponse(general_payload)
            if "paid-1" in url:
                return _FakeResponse(paid_entrants_payload)
            if "budget-1" in url:
                return _FakeResponse(budget_entrants_payload)
            return _FakeResponse({"data": []})

        service = self._service(client=MireaClient(opener=opener))
        result = service.run_source("src-paid")

        # Бюджетный срез не затронут платными конкурсами.
        budget_snapshot = result["result"]["snapshot"]
        self.assertEqual(16, budget_snapshot.plan)
        self.assertEqual(285, budget_snapshot.total_applications)
        self.assertEqual(1, SnapshotRepository().count())

        # Платный срез: план — только с типа 6, «всего» — сумма по 5/6,
        # приоритеты/согласия — из списков платного конкурса.
        paid_snapshot = result["result"]["paid_snapshot"]
        self.assertIsNotNone(paid_snapshot)
        self.assertEqual(65, paid_snapshot.plan)
        self.assertEqual(120, paid_snapshot.total_applications)
        self.assertEqual(1, paid_snapshot.priority_1_count)
        self.assertEqual(2, paid_snapshot.priority_2_count)
        self.assertEqual(1, paid_snapshot.consent_priority_1_count)
        self.assertEqual(1, paid_snapshot.consent_priority_2_count)
        self.assertEqual("2026-06-30", paid_snapshot.snapshot_date.isoformat())
        self.assertEqual(1, PaidSnapshotRepository().count())
        stored = PaidSnapshotRepository().latest()
        self.assertEqual("src-paid", stored.direction_source_id)
        self.assertEqual(65, stored.plan)

    def test_run_source_without_paid_competitions_skips_paid_snapshot(self) -> None:
        source = DirectionSource(
            id="src-no-paid",
            name="Управление данными",
            slug="data",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=budget-1&edu_level=2",
            source_type="entrants_api",
            competition_id="budget-1",
        )
        SourceRepository().upsert(source)
        general_payload = [
            {
                "title": "Управление данными",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 28,
                        "applicationsCount": 100,
                        "compIds": ["budget-1"],
                    },
                ],
            }
        ]
        entrants_payload = {
            "data": [{"plan": 28, "entrants": [{"id": "1", "priority": 1}]}]
        }

        def opener(request, timeout):
            url = request.full_url
            if "competitions_api?edu_level_id=2" in url:
                return _FakeResponse(general_payload)
            return _FakeResponse(entrants_payload)

        service = self._service(client=MireaClient(opener=opener))
        result = service.run_source("src-no-paid")
        self.assertIsNone(result["result"]["paid_snapshot"])
        self.assertEqual(0, PaidSnapshotRepository().count())

    def test_run_source_skips_paid_snapshot_when_paid_api_unavailable(self) -> None:
        source = DirectionSource(
            id="src-paid-unavailable",
            name="Платное недоступно",
            slug="paid-unavailable",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=budget-1&edu_level=2",
            source_type="entrants_api",
            competition_id="budget-1",
        )
        SourceRepository().upsert(source)
        payload = {"data": [{"plan": 10, "entrants": [{"id": "1", "priority": 1}]}]}
        service = self._service(
            client=MireaClient(opener=lambda request, timeout: _FakeResponse(payload))
        )

        with patch.object(
            service,
            "_sync_paid_snapshot",
            side_effect=MireaClientError("paid unavailable"),
        ):
            result = service.run_source("src-paid-unavailable")

        self.assertIsNotNone(result["result"]["snapshot"])
        self.assertIsNone(result["result"]["paid_snapshot"])
        self.assertEqual(1, SnapshotRepository().count())
        self.assertEqual(0, PaidSnapshotRepository().count())

    def test_run_source_propagates_unexpected_paid_snapshot_errors(self) -> None:
        source = DirectionSource(
            id="src-paid-bug",
            name="Платное с багом",
            slug="paid-bug",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=budget-1&edu_level=2",
            source_type="entrants_api",
            competition_id="budget-1",
        )
        SourceRepository().upsert(source)
        payload = {"data": [{"plan": 10, "entrants": [{"id": "1", "priority": 1}]}]}
        service = self._service(
            client=MireaClient(opener=lambda request, timeout: _FakeResponse(payload))
        )

        with patch.object(
            service, "_sync_paid_snapshot", side_effect=ValueError("paid mapping bug")
        ):
            with self.assertRaisesRegex(ValueError, "paid mapping bug"):
                service.run_source("src-paid-bug")

    def test_run_all_edu_level_filter_syncs_only_that_level(self) -> None:
        bachelor = DirectionSource(
            id="src-bak",
            name="Бакалавр",
            slug="bak",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=b-1&edu_level=2",
            source_type="entrants_api",
            competition_id="b-1",
            edu_level=2,
        )
        master = DirectionSource(
            id="src-mag",
            name="Магистр",
            slug="mag",
            source_url="https://priem.mirea.ru/competitions_api/entrants?competitions[]=m-1&edu_level=5",
            source_type="entrants_api",
            competition_id="m-1",
            edu_level=5,
        )
        SourceRepository().upsert(bachelor)
        SourceRepository().upsert(master)

        def opener(request, timeout):
            url = request.full_url
            if "competitions_api?edu_level_id" in url:
                return _FakeResponse([])
            return _FakeResponse(
                {"data": [{"entrants": [{"id": "1", "priority": 1, "accepted": 1}]}]}
            )

        service = self._service(client=MireaClient(opener=opener))

        # Только магистратура (edu_level=5): бакалаврский источник пропущен.
        master_run = service.run_all(edu_level=5)
        self.assertEqual(1, len(master_run["results"]))
        self.assertEqual(
            "src-mag", master_run["results"][0]["snapshot"].direction_source_id
        )

        # edu_level=None — оба уровня (прежнее поведение).
        all_run = service.run_all()
        self.assertEqual(2, len(all_run["results"]))

    def test_run_html_fallback_source_parses_table_rows(self) -> None:
        source = DirectionSource(
            id="src-html",
            name="HTML",
            slug="html",
            source_url="https://priem.mirea.ru/accepted-entrants-list/competition?comp_ids=1",
            source_type="html_fallback",
        )
        SourceRepository().upsert(source)
        html = """
        <html>
          <body>
            <table>
              <tr>
                <th>id</th><th>priority</th><th>accepted</th><th>iHP</th><th>iHPO</th>
              </tr>
              <tr>
                <td>1</td><td>1</td><td>1</td><td>1</td><td>0</td>
              </tr>
            </table>
          </body>
        </html>
        """
        service = self._service(
            client=MireaClient(
                opener=lambda request, timeout: _FakeResponse({"html": html})
            )
        )
        with patch.object(
            service._client,
            "fetch_text",
            return_value=SimpleNamespace(
                url=source.source_url,
                status_code=200,
                raw_text=html,
                raw_json=html,
                checksum="abc",
            ),
        ):
            result = service.run_source("src-html")
        self.assertEqual(1, result["result"]["snapshot"].total_applications)
        self.assertEqual(1, result["result"]["snapshot"].consent_count)
        self.assertEqual(1, result["result"]["snapshot"].consent_priority_1_count)
        self.assertEqual(1, result["result"]["snapshot"].original_priority_1_count)
