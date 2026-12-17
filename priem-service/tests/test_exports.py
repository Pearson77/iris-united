from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.database import reset_database
from domain.models import DailySnapshot, DirectionSource, HistoricalBaseline
from application.services.export_application_service import (
    ExportApplicationService,
    _snapshot_budget_delta_row,
    _snapshot_paid_delta_row,
)
from infrastructure.repositories.historical_repository import HistoricalRepository
from infrastructure.repositories.snapshot_repository import (
    PaidSnapshotRepository,
    SnapshotRepository,
)
from infrastructure.repositories.source_repository import SourceRepository


class ExportServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def _seed(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Fullstack",
                slug="fullstack",
                source_url="https://example.test",
                source_type="entrants_api",
                sort_order=1,
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 27),
                captured_at=datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=7,
                priority_1_count=3,
                priority_2_count=2,
                consent_count=4,
                original_priority_1_count=1,
                original_priority_2_count=1,
                consent_priority_1_count=2,
                consent_priority_2_count=1,
                plan=20,
                target_plan=4,
                target_applications=3,
            )
        )
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    id=None,
                    year=2024,
                    snapshot_date=date(2024, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=5,
                ),
                HistoricalBaseline(
                    id=None,
                    year=2023,
                    snapshot_date=date(2023, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=4,
                ),
            ]
        )

    def _service(self, tmpdir: str) -> ExportApplicationService:
        return ExportApplicationService(
            snapshot_repository=SnapshotRepository(),
            source_repository=SourceRepository(),
            historical_repository=HistoricalRepository(),
            storage_dir=tmpdir,
        )

    def test_creates_daily_xlsx_and_png(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            xlsx_record = service.create_daily_export("xlsx")
            png_record = service.create_daily_export("png")
            self.assertEqual("2026-06-27", xlsx_record["snapshot_date"])
            self.assertEqual("2026-06-27", png_record["snapshot_date"])
            self.assertTrue(Path(xlsx_record["file_path"]).exists())
            self.assertTrue(Path(png_record["file_path"]).exists())
            with ZipFile(xlsx_record["file_path"]) as archive:
                self.assertIn("xl/worksheets/sheet1.xml", archive.namelist())
                sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertIn("ВСЕГО с квотами и целевиками", sheet)
                self.assertIn("Бюджетных мест", sheet)
                self.assertIn("Согласие и 1 приоритет", sheet)
                self.assertIn("Целевых мест", sheet)
                self.assertIn("Заявлений на целевое", sheet)
                self.assertNotIn("Подлинники и 1 приоритет", sheet)
                self.assertNotIn("Подлинники и 2 приоритет", sheet)
            self.assertTrue(
                Path(png_record["file_path"])
                .read_bytes()
                .startswith(b"\x89PNG\r\n\x1a\n")
            )

    def test_creates_paid_daily_xlsx_and_png(self) -> None:
        self._seed()
        PaidSnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 28),
                captured_at=datetime(2026, 6, 28, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=120,
                priority_1_count=1,
                priority_2_count=2,
                consent_count=2,
                original_priority_1_count=0,
                original_priority_2_count=0,
                consent_priority_1_count=1,
                consent_priority_2_count=1,
                plan=65,
            )
        )
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            xlsx_record = service.create_daily_export("xlsx", scope="paid")
            png_record = service.create_daily_export("png", scope="paid")
            # Дата по умолчанию — последний платный срез, а не бюджетный (27-е).
            self.assertEqual("2026-06-28", xlsx_record["snapshot_date"])
            self.assertEqual("2026-06-28", png_record["snapshot_date"])
            self.assertEqual("daily_paid_stats", xlsx_record["report_type"])
            self.assertTrue(
                Path(xlsx_record["file_path"]).name.startswith("daily_paid_")
            )
            with ZipFile(xlsx_record["file_path"]) as archive:
                sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertIn("Статистика на ПЛАТНОЕ", sheet)
                self.assertIn("ВСЕГО заявлений на платное", sheet)
                self.assertIn("Платных мест", sheet)
                self.assertIn("Договор и 1 приоритет", sheet)
                self.assertNotIn("Целевых мест", sheet)
                self.assertNotIn("Заявлений на целевое", sheet)
            self.assertTrue(
                Path(png_record["file_path"])
                .read_bytes()
                .startswith(b"\x89PNG\r\n\x1a\n")
            )

    def test_paid_delta_row_has_no_target_columns(self) -> None:
        previous = DailySnapshot(
            direction_source_id="src-1",
            snapshot_date=date(2026, 6, 30),
            captured_at=datetime(2026, 6, 30, 10, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            total_applications=100,
            priority_1_count=4,
            priority_2_count=3,
            consent_count=3,
            original_priority_1_count=0,
            original_priority_2_count=0,
            consent_priority_1_count=1,
            consent_priority_2_count=1,
            plan=65,
        )
        current = DailySnapshot(
            direction_source_id="src-1",
            snapshot_date=date(2026, 7, 1),
            captured_at=datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            total_applications=120,
            priority_1_count=5,
            priority_2_count=3,
            consent_count=4,
            original_priority_1_count=0,
            original_priority_2_count=0,
            consent_priority_1_count=2,
            consent_priority_2_count=1,
            plan=65,
        )

        row = _snapshot_paid_delta_row("Fullstack", current, previous)

        self.assertEqual(7, len(row))
        self.assertEqual(65, row[2])
        self.assertEqual({"value": 120, "delta": 20}, row[1])
        self.assertEqual({"value": 5, "delta": 1}, row[3])
        self.assertEqual({"value": 2, "delta": 1}, row[5])

    def test_daily_png_rows_do_not_add_deltas_for_constant_target_counts(self) -> None:
        previous = DailySnapshot(
            direction_source_id="src-1",
            snapshot_date=date(2026, 6, 30),
            captured_at=datetime(2026, 6, 30, 10, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            total_applications=10,
            priority_1_count=4,
            priority_2_count=3,
            consent_count=3,
            original_priority_1_count=0,
            original_priority_2_count=0,
            consent_priority_1_count=1,
            consent_priority_2_count=1,
            plan=20,
            target_plan=4,
            target_applications=1,
        )
        current = DailySnapshot(
            direction_source_id="src-1",
            snapshot_date=date(2026, 7, 1),
            captured_at=datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc),
            source_updated_at=None,
            total_applications=13,
            priority_1_count=5,
            priority_2_count=3,
            consent_count=4,
            original_priority_1_count=0,
            original_priority_2_count=0,
            consent_priority_1_count=2,
            consent_priority_2_count=1,
            plan=20,
            target_plan=4,
            target_applications=2,
        )

        row = _snapshot_budget_delta_row("Fullstack", current, previous)

        self.assertEqual(20, row[2])
        self.assertEqual(4, row[7])
        self.assertEqual(2, row[8])
        self.assertEqual({"value": 13, "delta": 3}, row[1])
        self.assertEqual({"value": 5, "delta": 1}, row[3])

    def test_daily_png_handles_mixed_source_updated_at_timezone_values(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Fullstack",
                slug="fullstack",
                source_url="https://example.test",
                source_type="entrants_api",
                sort_order=1,
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 30),
                captured_at=datetime(2026, 6, 30, 10, 0, tzinfo=timezone.utc),
                source_updated_at=datetime(2026, 6, 30, 9, 0),
                total_applications=1,
                priority_1_count=1,
                priority_2_count=0,
                consent_count=1,
                original_priority_1_count=1,
                original_priority_2_count=0,
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 30),
                captured_at=datetime(2026, 6, 30, 11, 0, tzinfo=timezone.utc),
                source_updated_at=datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc),
                total_applications=2,
                priority_1_count=2,
                priority_2_count=0,
                consent_count=2,
                original_priority_1_count=2,
                original_priority_2_count=0,
            )
        )
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            png_record = service.create_daily_export(
                "png", snapshot_date=date(2026, 6, 30)
            )
            self.assertTrue(
                Path(png_record["file_path"])
                .read_bytes()
                .startswith(b"\x89PNG\r\n\x1a\n")
            )

    def test_daily_png_subtitle_uses_latest_snapshot_per_source_only(self) -> None:
        SourceRepository().upsert(
            DirectionSource(
                id="src-1",
                name="Fullstack",
                slug="fullstack",
                source_url="https://example.test",
                source_type="entrants_api",
                sort_order=1,
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 7, 1),
                captured_at=datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc),
                source_updated_at=datetime(2026, 7, 1, 18, 27, tzinfo=timezone.utc),
                total_applications=0,
                priority_1_count=0,
                priority_2_count=0,
                consent_count=0,
                original_priority_1_count=0,
                original_priority_2_count=0,
            )
        )
        SnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 7, 1),
                captured_at=datetime(2026, 7, 1, 18, 33, tzinfo=timezone.utc),
                source_updated_at=datetime(2026, 7, 1, 17, 31),
                total_applications=2,
                priority_1_count=1,
                priority_2_count=1,
                consent_count=1,
                original_priority_1_count=0,
                original_priority_2_count=0,
            )
        )
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)

            latest = service._latest_source_updated_at_for_date(date(2026, 7, 1))

        self.assertEqual(datetime(2026, 7, 1, 17, 31), latest)

    def test_creates_comparison_exports(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            xlsx_record = service.create_comparison_export("xlsx")
            png_record = service.create_comparison_export("png")
            self.assertEqual("2026-06-27", xlsx_record["snapshot_date"])
            self.assertEqual("2026-06-27", png_record["snapshot_date"])
            self.assertTrue(Path(xlsx_record["file_path"]).exists())
            self.assertTrue(Path(png_record["file_path"]).exists())
            with ZipFile(xlsx_record["file_path"]) as archive:
                self.assertIn("xl/worksheets/sheet1.xml", archive.namelist())
            self.assertTrue(
                Path(png_record["file_path"])
                .read_bytes()
                .startswith(b"\x89PNG\r\n\x1a\n")
            )

    def _seed_paid_comparison(self) -> None:
        """Платковый срез на 27-е + платковый baseline того же дня 2025 года.

        Дополнительно кладём бюджетный baseline на тот же день/направление, чтобы
        убедиться, что платковое сравнение не подхватывает бюджетные строки.
        """
        PaidSnapshotRepository().add(
            DailySnapshot(
                direction_source_id="src-1",
                snapshot_date=date(2026, 6, 27),
                captured_at=datetime(2026, 6, 27, 10, 0, tzinfo=timezone.utc),
                source_updated_at=None,
                total_applications=90,
                priority_1_count=4,
                priority_2_count=2,
                consent_count=3,
                original_priority_1_count=0,
                original_priority_2_count=0,
                consent_priority_1_count=2,
                consent_priority_2_count=1,
                plan=50,
            )
        )
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=70,
                    admission_type="paid",
                ),
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="plan",
                    metric_value=40,
                    admission_type="paid",
                ),
                # Бюджетный baseline того же дня — платка его игнорирует.
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=999,
                    admission_type="budget",
                ),
            ]
        )

    def test_creates_paid_comparison_exports(self) -> None:
        self._seed()
        self._seed_paid_comparison()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)
            xlsx_record = service.create_comparison_export("xlsx", scope="paid")
            png_record = service.create_comparison_export("png", scope="paid")
            self.assertEqual("historical_comparison_paid", xlsx_record["report_type"])
            self.assertEqual("paid", xlsx_record["scope"])
            self.assertEqual("2026-06-27", xlsx_record["snapshot_date"])
            self.assertTrue(
                Path(xlsx_record["file_path"]).name.startswith("comparison_paid_")
            )
            with ZipFile(xlsx_record["file_path"]) as archive:
                sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertIn("ВСЕГО заявлений на платное", sheet)
                self.assertIn("С согласием", sheet)
                self.assertIn("Подлинник и 1 приоритет", sheet)
                self.assertNotIn("Платных мест", sheet)
                self.assertNotIn("Целевых мест", sheet)
            self.assertTrue(
                Path(png_record["file_path"])
                .read_bytes()
                .startswith(b"\x89PNG\r\n\x1a\n")
            )

    def test_paid_comparison_rows_ignore_budget_baseline(self) -> None:
        self._seed()
        self._seed_paid_comparison()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)

            _, rows, year = service._comparison_rows(date(2026, 6, 27), None, "paid")

        self.assertEqual(2025, year)
        total_row = next(row for row in rows if row[0] == "ВСЕГО заявлений на платное")
        # Текущее платковое значение (90) против платкового baseline (70), а не 999.
        self.assertEqual(["ВСЕГО заявлений на платное", 90, 70, 20], total_row)
        row_labels = [row[0] for row in rows]
        # «Число мест» (plan) и целевые исключены из сравнения (эталон изобр. 4).
        self.assertNotIn("Платных мест", row_labels)
        self.assertNotIn("Целевых мест", row_labels)
        self.assertIn("Подлинник и 1 приоритет", row_labels)

    def test_comparison_rows_use_same_day_last_year_baseline(self) -> None:
        self._seed()
        HistoricalRepository().add_many(
            [
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="plan",
                    metric_value=15,
                ),
                HistoricalBaseline(
                    id=None,
                    year=2025,
                    snapshot_date=date(2025, 6, 27),
                    direction_name="Fullstack",
                    direction_source_id="src-1",
                    metric_key="total_applications",
                    metric_value=5,
                ),
            ]
        )
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)

            headers, rows, year = service._comparison_rows(date(2026, 6, 27), None)

        self.assertEqual(2025, year)
        self.assertEqual(["Метрика", "Текущее значение", "2025", "Δ 2025"], headers)
        total_row = next(
            row for row in rows if row[0] == "ВСЕГО с квотами и целевиками"
        )

        self.assertEqual(["ВСЕГО с квотами и целевиками", 7, 5, 2], total_row)
        # Число мест и целевые метрики исключены из сравнения -> строк по ним нет;
        # зато есть подлинники по приоритетам (эталон изобр. 2).
        row_labels = [row[0] for row in rows]
        self.assertNotIn("Бюджетных мест", row_labels)
        self.assertNotIn("Целевых мест", row_labels)
        self.assertNotIn("Заявлений на целевое", row_labels)
        self.assertIn("Подлинник и 1 приоритет", row_labels)

    def test_comparison_png_rows_match_comparison_table_columns(self) -> None:
        self._seed()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)

            headers, rows, years, column_groups = service._comparison_table_rows(
                date(2026, 6, 27), None
            )

        self.assertEqual([2025, 2024, 2023], years)
        # Двухэтажная шапка: первый столбец + по три годовых подписи на каждую из
        # шести метрик (годы без приставки «с»).
        self.assertEqual(
            ["Направление"] + ["2025", "2024", "2023"] * 6,
            headers,
        )
        # Верхний этаж: по одной группе-метрике над тройкой годов (эталон изобр. 2).
        self.assertEqual(
            [
                ("Всего заявлений", 3),
                ("1 приоритет", 3),
                ("2 приоритет", 3),
                ("С согласием", 3),
                ("Подлинник и 1 приорит", 3),
                ("Подлинник и 2 приорит", 3),
            ],
            column_groups,
        )
        # Ширина групп покрывает все столбцы, кроме первого (названия направлений).
        self.assertEqual(len(headers) - 1, sum(span for _, span in column_groups))
        self.assertEqual("Fullstack", rows[0][0])
        self.assertEqual("Итого", rows[-1][0])
        # Историю в _seed задали только за 2024 и 2023, поэтому «с 2025» без данных
        # -> прочерк (delta None), а «с 2024»/«с 2023» считаются как обычно.
        self.assertEqual({"delta_only": None}, rows[0][1])
        self.assertEqual({"delta_only": 2}, rows[0][2])
        self.assertEqual({"delta_only": 3}, rows[0][3])

    def test_paid_comparison_png_uses_two_baseline_years(self) -> None:
        # У платки baseline есть только с 2025 -> сравнение показывает две годовые
        # колонки (с 2025 / с 2024), а не три, как у бюджета (эталон изобр. 4).
        self._seed()
        self._seed_paid_comparison()
        with TemporaryDirectory() as tmpdir:
            service = self._service(tmpdir)

            headers, rows, years, column_groups = service._comparison_table_rows(
                date(2026, 6, 27), None, "paid"
            )

        self.assertEqual([2025, 2024], years)
        self.assertEqual(["Направление"] + ["2025", "2024"] * 6, headers)
        self.assertEqual(
            [
                ("Всего заявлений", 2),
                ("1 приоритет", 2),
                ("2 приоритет", 2),
                ("С согласием", 2),
                ("Подлинник и 1 приорит", 2),
                ("Подлинник и 2 приорит", 2),
            ],
            column_groups,
        )


class ProgramOrderTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_database()

    def _service(self, tmpdir: str) -> ExportApplicationService:
        return ExportApplicationService(
            snapshot_repository=SnapshotRepository(),
            source_repository=SourceRepository(),
            historical_repository=HistoricalRepository(),
            storage_dir=tmpdir,
        )

    def test_daily_rows_follow_program_order(self) -> None:
        # Заводим источники в "неправильном" алфавитном/произвольном порядке.
        raw_names = [
            ("s-kd", "Компьютерный дизайн"),
            ("s-fs", "Фуллстек разработка"),  # дефис в PROGRAM_ORDER, тут пробел
            ("s-kv", "Квантовое программирование"),
            ("s-uk", "Управление качеством"),
            ("s-other", "Совершенно другая программа"),  # нет в списке -> в конец
        ]
        for order, (sid, name) in enumerate(raw_names):
            SourceRepository().upsert(
                DirectionSource(
                    id=sid,
                    name=name,
                    slug=sid,
                    source_url="https://example.test",
                    source_type="entrants_api",
                    sort_order=order,
                )
            )
        with TemporaryDirectory() as tmpdir:
            rows = self._service(tmpdir)._daily_rows(date(2026, 6, 27), "budget")
        names_in_order = [row[0] for row in rows]
        self.assertEqual(
            [
                "Фуллстек разработка",
                "Компьютерный дизайн",
                "Квантовое программирование",
                "Управление качеством",
                "Совершенно другая программа",
            ],
            names_in_order,
        )


class RedZeroGuardTest(unittest.TestCase):
    """Красный ноль в "Заявлений на целевое" гасится, когда целевых мест 0."""

    RED = (255, 218, 218)  # zero_bg из write_png_table

    def _red_row_bands(self, path: Path) -> int:
        """Число различимых горизонтальных полос с красной заливкой."""
        from PIL import Image

        image = Image.open(path).convert("RGB")
        pixels = image.load()
        width, height = image.size
        red_rows = [
            y
            for y in range(height)
            if any(pixels[x, y] == self.RED for x in range(0, width, 2))
        ]
        bands = 0
        previous = None
        for y in red_rows:
            if previous is None or y - previous > 1:
                bands += 1
            previous = y
        return bands

    def test_zero_target_applications_not_red_when_no_target_places(self) -> None:
        from infrastructure.reports.report_render import write_png_table

        headers = [
            "напр",
            "ВСЕГО",
            "Бюдж",
            "П1",
            "П2",
            "С1",
            "С2",
            "Цел.мест",
            "Цел.заявл",
        ]
        # Cols 5,6 ненулевые, чтобы краснеть мог ТОЛЬКО столбец 8 (целевые заявл.).
        rows = [
            # целевых мест 0 -> ноль заявлений ожидаем, красным НЕ красим
            ["A", 1, 2, 3, 4, {"value": 1, "delta": 0}, {"value": 1, "delta": 0}, 0, 0],
            # целевых мест 5, но заявлений 0 -> это красный
            ["B", 1, 2, 3, 4, {"value": 1, "delta": 0}, {"value": 1, "delta": 0}, 5, 0],
        ]
        with TemporaryDirectory() as tmpdir:
            path = write_png_table(
                Path(tmpdir) / "guard.png",
                "t",
                headers,
                rows,
                red_zero_columns={5, 6, 8},
                red_zero_guards={8: 7},
            )
            # Ровно одна строка (B) окрашена; строка A с нулём целевых мест — нет.
            self.assertEqual(1, self._red_row_bands(path))

            path_no_guard = write_png_table(
                Path(tmpdir) / "no_guard.png",
                "t",
                headers,
                rows,
                red_zero_columns={5, 6, 8},
            )
            # Без guard краснеют обе строки.
            self.assertEqual(2, self._red_row_bands(path_no_guard))
