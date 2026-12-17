"""Contact purpose for exports; compatible with older users-service replies."""


def email_kind(contact):
    if contact.get("type") != "email":
        return None
    if contact.get("email_kind") in ("work", "personal"):
        return contact["email_kind"]
    domain = str(contact.get("value") or "").strip().casefold().rpartition("@")[2]
    return "work" if domain in {"mirea.ru", "edu.mirea.ru"} else "personal"
