"""Local grammatical rules for event documents; no network or LLM calls.

The dictionary is loaded lazily and reused only by document generation jobs.
Names, abbreviations and the dependent part of event titles remain unchanged.
"""
from functools import lru_cache
import re

MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря")


@lru_cache(maxsize=1)
def morphology():
    import pymorphy3
    return pymorphy3.MorphAnalyzer()


def long_date(day):
    return f"{day.day} {MONTHS[day.month - 1]} {day.year} года" if day else "__ __________ ____ года"


def gender(person):
    words = (person or {}).get("full_name", "").split()
    if len(words) > 2:
        patronymic = words[2].lower()
        if patronymic.endswith(("вна", "чна", "кызы")):
            return "femn"
        if patronymic.endswith(("ич", "оглы")):
            return "masc"
    for word in words[1:2]:
        genders = {p.tag.gender for p in morphology().parse(word) if "Name" in p.tag
            and p.tag.gender in ("femn", "masc")}
        if len(genders) == 1:
            return next(iter(genders))
    return None


def _case(word, value):
    if word.isupper():
        return value.upper()
    return value.capitalize() if word[:1].isupper() else value


def personal_name(person, case="nomn"):
    name = (person or {}).get("full_name") or "________________"
    if case == "nomn":
        return name
    sex = gender(person)
    result = []
    for index, word in enumerate(name.split()):
        kind = ("Surn", "Name", "Patr")[min(index, 2)]
        pieces = []
        parts = word.split("-")
        for part_index, part in enumerate(parts):
            if not re.fullmatch("[А-Яа-яЁё]+", part):
                pieces.append(part)
                continue
            # Dictionary heuristics misread rare surnames such as Миронов as
            # plural nouns. Their regular surname endings are unambiguous here.
            lower = part.lower()
            regular = None
            if index == 0 and case in ("gent", "accs"):
                # Prefixes such as Бонч- and indeclinable surnames retain
                # their form; grammatical gender comes from the person's name.
                if (part_index == 0 and len(parts) > 1 and lower == "бонч") or lower.endswith(("их", "ых", "ко", "о", "е", "и", "у", "ю", "э")):
                    pieces.append(part)
                    continue
                if sex == "femn" and re.search(r"[бвгджзйклмнпрстфхцчшщь]$", lower):
                    pieces.append(part)
                    continue
                if sex == "masc" and lower.endswith(("ов", "ев", "ёв", "ин", "ын", "ич")):
                    regular = lower + "а"
                elif sex == "masc" and lower.endswith("ь"):
                    regular = lower[:-1] + "я"
                elif sex == "femn" and lower.endswith(("ова", "ева", "ёва", "ина", "ына")):
                    regular = lower[:-1] + ("ой" if case == "gent" else "у")
                elif sex == "masc" and lower.endswith(("ский", "цкий")):
                    regular = lower[:-2] + "ого"
                elif sex == "femn" and lower.endswith(("ская", "цкая")):
                    regular = lower[:-2] + ("ой" if case == "gent" else "ую")
            if regular is not None:
                pieces.append(_case(part, regular))
                continue
            parses = morphology().parse(part)
            candidates = [p for p in parses if kind in p.tag and p.tag.case == "nomn"
                and p.tag.number == "sing" and (sex is None or p.tag.gender in (sex, None))]
            candidates = candidates or [p for p in parses if p.tag.POS in ("NOUN", "ADJF")
                and p.tag.case == "nomn" and (sex is None or p.tag.gender in (sex, None))]
            parsed = next(iter(candidates), None)
            wanted = {case}
            if case == "accs":
                wanted.add("anim")
            form = parsed.inflect(wanted) if parsed is not None else None
            pieces.append(_case(part, form.word) if form is not None else part)
        result.append("-".join(pieces))
    return " ".join(result)


def initials(person, case="nomn"):
    words = personal_name(person, case).split()
    return words[0] + " " + " ".join(word[0] + "." for word in words[1:]
        if word.casefold() not in {"оглы", "кызы"}) if len(words) > 1 else " ".join(words)


def department_tail(department):
    return re.sub(r"^кафедра\s+", "", (department.get("name") or "________________").strip(), flags=re.I)


def joined(values):
    return " и ".join(values) if len(values) < 3 else ", ".join(values[:-1]) + " и " + values[-1]


def departments_genitive(departments, fallback=""):
    if not departments:
        return "кафедры " + re.sub(r"^кафедра\s+", "", fallback.strip(), flags=re.I) if fallback else "кафедры ________________"
    return ("кафедры " if len(departments) == 1 else "кафедр ") + joined([department_tail(d) for d in departments])


def event_title(title, case):
    """Inflect the initial noun group only; retain brands and quoted subjects."""
    title = re.sub(r"\s+", " ", title).strip() or "________________"
    # A title without an initial event noun is quoted rather than guessed.
    match = re.match(r"^([А-Яа-яЁё-]+(?:\s+[А-Яа-яЁё-]+){0,3})(.*)$", title)
    if not match:
        return f"мероприятии «{title}»" if case == "loct" else f"мероприятия «{title}»"
    words = match.group(1).split()
    prefix, consumed = [], 0
    found_noun = False
    for word in words:
        if word.isupper():
            break
        candidates = morphology().parse(word)
        parsed = next((p for p in candidates if p.tag.case == "nomn" and p.tag.POS in ("ADJF", "PRTF", "NOUN")), None)
        if parsed is None:
            break
        # In compound nouns both halves may need inflection (круглый стол-семинар).
        form = parsed.inflect({case})
        if form is None:
            break
        prefix.append(form.word)
        consumed += len(word) + (1 if consumed else 0)
        if parsed.tag.POS == "NOUN":
            found_noun = True
            break
    if not found_noun:
        return f"мероприятии «{title}»" if case == "loct" else f"мероприятия «{title}»"
    return " ".join(prefix) + title[consumed:]


def participation_title(title):
    phrase = event_title(title, "loct")
    preposition = "во" if re.match(r"^(?:в[бвгджзклмнпрстфхцчшщ]|ф[сзшжр])", phrase, re.I) else "в"
    return preposition + " " + phrase


def accompanying_staff(department):
    person = department.get("accompanying")
    if not person:
        return "________________ кафедры " + department_tail(department) + " ________________"
    position = (person.get("position") or "сотрудник").lower()
    # Only the job's initial adjective/noun changes; its dependencies retain case.
    words = position.split()
    result = []
    for index, word in enumerate(words):
        parses = [p for p in morphology().parse(word)
            if p.tag.case == "nomn" and p.tag.number == "sing"
            and p.tag.POS in ("ADJF", "PRTF", "NOUN")]
        # Старший has both noun and adjective readings. Prefer the adjective
        # before another word so the following noun is also inflected.
        parsed = next((p for p in parses if p.tag.POS in ("ADJF", "PRTF")), None) if index < len(words) - 1 else None
        parsed = parsed or next(iter(parses), None)
        form = parsed.inflect({"accs", "anim", "sing"}) if parsed else None
        result.append(form.word if form else word)
        if parsed is None or parsed.tag.POS == "NOUN":
            result.extend(words[index + 1:])
            break
    role = " ".join(result)
    department_match = re.search(r"\bкафедр(?:ой|ы)\b", role)
    if department_match:
        role = role[:department_match.end()] + " " + department_tail(department)
    else:
        role += " кафедры " + department_tail(department)
    return role + " " + personal_name(person, "accs")


def control_staff(department):
    person = department.get("signatory", department.get("head"))
    if department.get("control_exception"):
        return "заместителя заведующего кафедрой профессора " + personal_name(person, "accs")
    if "и. о." in department.get("signature_role", ""):
        role = "исполняющую обязанности" if gender(person) == "femn" else "исполняющего обязанности"
        return role + " заведующего кафедрой " + department_tail(department) + " " + personal_name(person, "accs")
    role = "заведующую" if gender(person) == "femn" else "заведующего"
    return role + " кафедрой " + department_tail(department) + " " + personal_name(person, "accs")


def accompanying_caption(person):
    sex = gender(person)
    word = "сопровождающая" if sex == "femn" else "сопровождающий" if sex == "masc" else "сопровождение студентов"
    return ((person or {}).get("position") or "________________") + ", " + word
