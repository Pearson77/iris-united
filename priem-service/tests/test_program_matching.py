from __future__ import annotations

import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.models import DirectionSource
from application.services.mirea_program_matching import (
    applications_total_for_programs,
    budget_plan_for_programs,
    matched_programs_for_source,
    paid_applications_total_for_programs,
    paid_competitions_for_programs,
    paid_plan_for_competitions,
    target_totals_for_programs,
)


def _source(name: str, competition_id: str | None) -> DirectionSource:
    return DirectionSource(
        id="s",
        name=name,
        slug="s",
        source_url="https://example.test",
        source_type="entrants_api",
        competition_id=competition_id,
        edu_level=2,
    )


class ProgramMatchingTest(unittest.TestCase):
    def test_competition_id_match_excludes_name_lookalikes(self) -> None:

        # ("...электроника и наноэлектроника"). The source's competition_id only

        # pulled in, otherwise целевые места / целевые заявления double-count.
        programs = [
            {
                "title": "Наноэлектроника",
                "programSubjectTitle": "11.03.04 Электроника и наноэлектроника",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 25,
                        "applicationsCount": 300,
                        "compIds": ["budget-nano"],
                    },
                    {
                        "compTypeId": "3",
                        "plan": 20,
                        "applicationsCount": 3,
                        "compIds": ["target-nano"],
                    },
                ],
            },
            {
                "title": "Электронные приборы и устройства",
                "programSubjectTitle": "11.03.04 Электроника и наноэлектроника",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 25,
                        "applicationsCount": 200,
                        "compIds": ["budget-epu"],
                    },
                    {
                        "compTypeId": "3",
                        "plan": 2,
                        "applicationsCount": 0,
                        "compIds": ["target-epu"],
                    },
                ],
            },
        ]
        source = _source("Наноэлектроника", "budget-nano")
        matched = matched_programs_for_source(source, programs)
        self.assertEqual(1, len(matched))
        self.assertEqual("Наноэлектроника", matched[0]["title"])
        self.assertEqual((20, 3), target_totals_for_programs(matched))

    def test_falls_back_to_name_when_competition_id_absent(self) -> None:
        programs = [
            {
                "title": "Управление данными",
                "programSubjectTitle": "09.03.03 Прикладная информатика",
                "competitions": [
                    {
                        "compTypeId": "3",
                        "plan": 4,
                        "applicationsCount": 1,
                        "compIds": ["target-1"],
                    },
                ],
            }
        ]
        source = _source("Прикладная информатика", "missing")
        matched = matched_programs_for_source(source, programs)
        self.assertEqual(1, len(matched))
        self.assertEqual((4, 1), target_totals_for_programs(matched))

    def test_missing_target_competition_means_zero_target_totals(self) -> None:
        programs = [
            {
                "title": "Компьютерный дизайн",
                "programSubjectTitle": "09.03.03 Прикладная информатика",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 25,
                        "applicationsCount": 300,
                        "compIds": ["budget-1"],
                    },
                    {
                        "compTypeId": "2",
                        "plan": 3,
                        "applicationsCount": 2,
                        "compIds": ["quota-1"],
                    },
                ],
            }
        ]
        self.assertEqual((0, 0), target_totals_for_programs(programs))

    def test_zero_target_plan_forces_zero_target_applications(self) -> None:
        programs = [
            {
                "title": "Тестовая программа",
                "programSubjectTitle": "09.03.03 Прикладная информатика",
                "competitions": [
                    {
                        "compTypeId": "3",
                        "plan": 0,
                        "applicationsCount": 5,
                        "compIds": ["target-1"],
                    },
                ],
            }
        ]
        self.assertEqual((0, 0), target_totals_for_programs(programs))

    def test_applications_total_sums_budget_and_excludes_paid_and_bvi(self) -> None:
        # "ВСЕГО с квотами и целевиками": общий конкурс (4) + особая квота (2) +
        # целевое (3) + отдельная квота (7). БВИ (1) и платные (6/5) не входят.
        programs = [
            {
                "title": "Фуллстек разработка",
                "competitions": [
                    {"compTypeId": "4", "applicationsCount": 621, "compIds": ["c4"]},
                    {"compTypeId": "1", "applicationsCount": 9, "compIds": ["c1"]},
                    {"compTypeId": "2", "applicationsCount": 6, "compIds": ["c2"]},
                    {"compTypeId": "3", "applicationsCount": 13, "compIds": ["c3"]},
                    {"compTypeId": "7", "applicationsCount": 38, "compIds": ["c7"]},
                    {"compTypeId": "6", "applicationsCount": 316, "compIds": ["c6"]},
                    {"compTypeId": "5", "applicationsCount": 2, "compIds": ["c5"]},
                ],
            }
        ]
        # 621 + 6 + 13 + 38 = 678 (БВИ 9 и платные 316/2 исключены)
        self.assertEqual(678, applications_total_for_programs(programs))

    def test_applications_total_zero_padded_comp_type_id(self) -> None:
        # entrants-API отдаёт compTypeId в виде "04" — нормализация не должна ломать подсчёт.
        programs = [
            {
                "competitions": [
                    {"compTypeId": "04", "applicationsCount": 10, "compIds": ["x"]}
                ]
            }
        ]
        self.assertEqual(10, applications_total_for_programs(programs))

    def test_applications_total_none_without_budget_competitions(self) -> None:
        programs = [
            {
                "competitions": [
                    {"compTypeId": "6", "applicationsCount": 300, "compIds": ["paid"]}
                ]
            }
        ]
        self.assertIsNone(applications_total_for_programs(programs))
        self.assertIsNone(applications_total_for_programs([]))

    def test_budget_plan_sums_general_special_target_and_separate_quota(self) -> None:
        # «Бюджетных мест»: общий конкурс (4) + особая квота (2) + целевое (3) +
        # отдельная квота (7). БВИ (1) и платные (6/5) в план не входят.
        programs = [
            {
                "title": "Фуллстек разработка",
                "competitions": [
                    {"compTypeId": "4", "plan": 25, "compIds": ["c4"]},
                    {"compTypeId": "1", "plan": 25, "compIds": ["c1"]},
                    {"compTypeId": "2", "plan": 3, "compIds": ["c2"]},
                    {"compTypeId": "3", "plan": 4, "compIds": ["c3"]},
                    {"compTypeId": "7", "plan": 2, "compIds": ["c7"]},
                    {"compTypeId": "6", "plan": 65, "compIds": ["c6"]},
                    {"compTypeId": "5", "plan": 65, "compIds": ["c5"]},
                ],
            }
        ]
        # 25 + 3 + 4 + 2 = 34 (БВИ 25 и платные 65/65 исключены)
        self.assertEqual(34, budget_plan_for_programs(programs))

    def test_budget_plan_zero_padded_comp_type_id(self) -> None:
        # entrants-API отдаёт compTypeId в виде "04" — нормализация не должна ломать подсчёт.
        programs = [
            {"competitions": [{"compTypeId": "04", "plan": 10, "compIds": ["x"]}]}
        ]
        self.assertEqual(10, budget_plan_for_programs(programs))

    def test_budget_plan_none_without_budget_competitions(self) -> None:
        programs = [
            {"competitions": [{"compTypeId": "6", "plan": 65, "compIds": ["paid"]}]}
        ]
        self.assertIsNone(budget_plan_for_programs(programs))
        self.assertIsNone(budget_plan_for_programs([]))

    def test_paid_competitions_take_plan_from_type_6_only(self) -> None:
        # У платных БВИ (5) и общего платного (6) plan — одни и те же места
        # программы; план не должен задваиваться.
        programs = [
            {
                "title": "Квантовое программирование",
                "competitions": [
                    {
                        "compTypeId": "4",
                        "plan": 16,
                        "applicationsCount": 285,
                        "compIds": ["c4"],
                    },
                    {
                        "compTypeId": "6",
                        "plan": 65,
                        "applicationsCount": 118,
                        "compIds": ["c6"],
                    },
                    {
                        "compTypeId": "5",
                        "plan": 65,
                        "applicationsCount": 0,
                        "compIds": ["c5"],
                    },
                ],
            }
        ]
        paid = paid_competitions_for_programs(programs)
        self.assertEqual(1, len(paid))
        self.assertEqual(["c6"], paid[0]["compIds"])
        self.assertEqual(65, paid_plan_for_competitions(paid))

    def test_paid_applications_total_sums_types_5_and_6(self) -> None:
        programs = [
            {
                "competitions": [
                    {"compTypeId": "4", "applicationsCount": 621, "compIds": ["c4"]},
                    {"compTypeId": "6", "applicationsCount": 316, "compIds": ["c6"]},
                    {"compTypeId": "5", "applicationsCount": 2, "compIds": ["c5"]},
                ],
            }
        ]
        self.assertEqual(318, paid_applications_total_for_programs(programs))

    def test_paid_totals_none_without_paid_competitions(self) -> None:
        programs = [
            {
                "competitions": [
                    {"compTypeId": "4", "applicationsCount": 100, "compIds": ["c4"]}
                ]
            }
        ]
        self.assertIsNone(paid_applications_total_for_programs(programs))
        self.assertEqual([], paid_competitions_for_programs(programs))
        self.assertIsNone(paid_plan_for_competitions([]))


if __name__ == "__main__":
    unittest.main()
