"""Current department scope for reports; independent of historical ledger snapshots."""
from fastapi import HTTPException
from src.services.users_client import UsersServiceError

async def visible_profiles(context, profile_ids, users_client):
    ids = {int(pid) for pid in profile_ids if int(pid) > 0}
    if context.can_view_reports_global:
        return ids
    if not context.can_view_reports or not context.subdivision_ids or not ids:
        return set()
    if users_client is None:
        raise HTTPException(status_code=503, detail='Не удалось проверить кафедру студентов')
    allowed = set()
    try:
        ordered = sorted(ids)
        for start in range(0, len(ordered), 500):
            people = await users_client.scope_info(ordered[start:start+500], strict=True)
            allowed.update(pid for pid, person in people.items() if person.get('kind') == 'student'
                and person.get('study_group_subdivision_id') in context.subdivision_ids)
    except UsersServiceError as exc:
        raise HTTPException(status_code=503, detail='Не удалось проверить кафедру студентов') from exc
    return allowed

async def require_visible_profile(context, profile_id, users_client):
    if profile_id not in await visible_profiles(context, [profile_id], users_client):
        raise HTTPException(status_code=404, detail='Студент недоступен')
