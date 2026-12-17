"""Published achievement rubric. New submissions freeze their tariff at submission."""
from decimal import Decimal

CATEGORIES = (
    ("project_work", "Проектно-трудовая деятельность", 0),
    ("competitions", "Соревнования, олимпиады и хакатоны", 3),
    ("academic", "Учебно-научная деятельность", 3),
    ("community", "Общественная активность и организаторство", 2),
    ("sport_creativity", "Спорт, творчество и личное развитие", 1),
    ("other", "Иные достижения", 0),
)
SUBTYPES = {
    "project_work": (
        ("internship", "Стажировка в профильной компании", 10),
        ("employment", "Трудоустройство по специальности или в РТУ МИРЭА", 15),
        ("startup", "Реализация стартапа", 10),
        ("university_project", "Реализация проекта в рамках университета", 10),
        ("other", "Иное", None),
    ),
    "academic": (
        ("publication", "Публикация статьи в журнале", 3),
        ("publication_presentation", "Публикация статьи в журнале (и выступление на конференции)", 5),
        ("patent", "Патент или регистрация программы ЭВМ", 5),
        ("other", "Иное", None),
    ),
}
LEVELS = (
    ("international", "Международный", "1.5"),
    ("national", "Всероссийский", "1.5"),
    ("city", "Городской", "1.3"),
    ("university", "Университетский", "1.3"),
    ("department", "Кафедральный", "1"),
    ("other", "Иное", "1"),
)
INVOLVEMENTS = (
    ("participant", "Участник", "1"),
    ("volunteer", "Волонтёр", "1.3"),
    ("organizer", "Организатор", "1.5"),
    ("prize_winner", "Призёр", "1.5"),
    ("winner", "Победитель", "2"),
)


def options(items, *, show_scoring=True):
    return [{"code": code, "title": title, "coefficient": float(value) if show_scoring else None} for code, title, value in items]


def category_rules(code):
    return {
        "scoring_kind": "subtypes" if code in SUBTYPES else "manual" if code == "other" else "weighted",
        "subtypes": [{"code": key, "title": title, "points": points} for key, title, points in SUBTYPES.get(code, ())],
    }


def prepare_score(category_code, base_points, subtype_code, level_code, involvement_code):
    """Validate only the fields applicable to the category; return its immutable snapshot."""
    result = dict(subtype_code=None, subtype_title="", scoring_mode="manual", base_points=None,
                  level_code=None, involvement_code=None, level_coefficient=None,
                  involvement_coefficient=None, calculated_points=None)
    if category_code in SUBTYPES:
        selected = next((row for row in SUBTYPES[category_code] if row[0] == subtype_code), None)
        if selected is None:
            raise ValueError("Выберите тип достижения")
        if level_code or involvement_code:
            raise ValueError("Для этой категории уровень и вовлечённость не применяются")
        code, title, points = selected
        result.update(subtype_code=code, subtype_title=title)
        if points is not None:
            result.update(scoring_mode="fixed", base_points=points, calculated_points=Decimal(points).quantize(Decimal("0.01")))
    elif category_code == "other":
        if subtype_code or level_code or involvement_code:
            raise ValueError("Баллы за иные достижения определяет проверяющий")
    else:
        if subtype_code:
            raise ValueError("Для этой категории тип достижения не применяется")
        level, involvement, points = score(base_points, level_code, involvement_code)
        result.update(scoring_mode="weighted", base_points=base_points, level_code=level_code,
                      involvement_code=involvement_code, level_coefficient=level,
                      involvement_coefficient=involvement, calculated_points=points)
    return result


def score(base_points, level_code, involvement_code):
    levels = {code: Decimal(value) for code, _, value in LEVELS}
    involvements = {code: Decimal(value) for code, _, value in INVOLVEMENTS}
    if level_code not in levels or involvement_code not in involvements:
        raise ValueError("Выберите уровень достижения и степень вовлечённости")
    level, involvement = levels[level_code], involvements[involvement_code]
    return level, involvement, (Decimal(base_points) * level * involvement).quantize(Decimal("0.01"))
