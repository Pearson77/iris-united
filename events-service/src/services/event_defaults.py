import re


def fundamental_department(name="", short_name=""):
    code = re.sub(r"[–—−]", "-", short_name).strip().upper()
    title = re.sub(r"[–—−]", "-", name).strip().casefold()
    return code in {"ФТМ", "ВМ-3", "ИГ", "ЭС"} or title in {
        "кафедра физики и технической механики", "кафедра высшей математики-3",
        "кафедра инженерной графики", "кафедра электротехнических систем",
    }
