"""The merged-institute export must retain offerings even when groups overlap."""

import sys
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from import_merged_institute import read_offerings  # noqa: E402


def test_read_offerings_keeps_two_profiles_of_one_group(tmp_path):
    path = tmp_path / "students.xlsx"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append([
        "ФИО", "@edu.mirea.ru", "Группа", "Выпускающее подр.",
        "Направление подготовки (специальность)", "Направленность",
    ])
    for number, profile in enumerate(("Профиль А", "Профиль Б"), 1):
        sheet.append([
            f"Студент {number}", f"student{number}@edu.mirea.ru", "РССО-03-24",
            "Кафедра систем (Кафедра)",
            "11.05.01 Радиоэлектронные системы (специальность ВО, ВО 2013)",
            profile,
        ])
    workbook.save(path)

    rows, offerings, groups = read_offerings(path)

    assert len(rows) == 2
    assert len(offerings) == 2
    assert {key[0] for key in offerings} == {"Кафедра систем"}
    assert {key[1] for key in offerings} == {"11.05.01"}
    assert len(groups["РССО-03-24"]) == 2
