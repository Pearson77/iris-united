"""Review scope comes from the student's current study-group department."""
from fastapi import HTTPException
from src.services.users_client import UsersServiceError


async def reviewable_profiles(context, profile_ids, users_client):
    ids = set(profile_ids)
    if context.can_review_global:
        return ids
    if not context.can_review or not context.subdivision_ids or not ids:
        return set()
    if users_client is None:
        raise HTTPException(status_code=503, detail="Справочник кафедр недоступен")
    allowed = set()
    try:
        ordered = sorted(ids)
        for start in range(0, len(ordered), 500):
            people = await users_client.scope_info(ordered[start:start + 500], strict=True)
            allowed.update(pid for pid, person in people.items()
                           if person.get("kind") == "student"
                           and person.get("study_group_subdivision_id") in context.subdivision_ids)
    except UsersServiceError as exc:
        raise HTTPException(status_code=503, detail="Не удалось проверить кафедру студента") from exc
    return allowed
