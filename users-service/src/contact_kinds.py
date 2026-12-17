"""Email purpose without changing the public contact transport type."""

EMAIL_KIND_SQL = """CASE WHEN type = 'email' THEN
    CASE WHEN lower(trim(value)) LIKE '%@mirea.ru'
           OR lower(trim(value)) LIKE '%@edu.mirea.ru'
         THEN 'work' ELSE 'personal' END
    ELSE NULL END"""


def email_kind(contact_type: str, value: str) -> str | None:
    if contact_type != "email":
        return None
    domain = value.strip().casefold().rpartition("@")[2]
    return "work" if domain in {"mirea.ru", "edu.mirea.ru"} else "personal"
