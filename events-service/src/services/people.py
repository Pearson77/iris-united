"""ФИО людей, записанных в мероприятии логином.

До того как контекст стал знать ФИО, «кто загрузил» и «кто принял» сохранялись
логином из шлюза («alekhin»). Идентификатор профиля при этом записан, поэтому
старые строки чинятся по нему при открытии карточки -- один раз: исправленное
сохраняется.
"""

from __future__ import annotations

from src.db.models import Event


def _looks_like_login(name: str) -> bool:
    # ФИО -- минимум два слова; логин -- одно слово без пробелов.
    return bool(name) and " " not in name.strip()


async def backfill_person_names(event: Event, users_client) -> None:
    if users_client is None:
        return
    documents = [
        d for d in event.documents
        if d.uploaded_by_profile_id and _looks_like_login(d.uploaded_by_name)
    ]
    review = bool(event.reviewed_by_profile_id) and _looks_like_login(event.reviewed_by_name)
    ids = [d.uploaded_by_profile_id for d in documents]
    if review:
        ids.append(event.reviewed_by_profile_id)
    if not ids:
        return
    names = await users_client.profile_names(ids)
    for document in documents:
        name = names.get(document.uploaded_by_profile_id)
        if name:
            document.uploaded_by_name = name[:255]
    if review and names.get(event.reviewed_by_profile_id):
        event.reviewed_by_name = names[event.reviewed_by_profile_id][:255]
