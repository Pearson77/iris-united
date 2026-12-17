import pytest
from src.services.audience_service import AudienceService, ActorScope
from src.db.models import BroadcastEnrollment
from tests.test_broadcast_suppression_independent import suppression_scene  # noqa: F401
from tests.test_email_audience_independent import email_scene  # noqa: F401


class ReferenceAudience(AudienceService):
    async def _resolve_study_groups(self, ids, codes, scope):
        wanted = set(await self.allowed_ids('study_group', ids, scope))
        return await self._education_profiles(lambda group: group.id in wanted, scope)


@pytest.mark.asyncio
async def test_index_preserves_overlapping_group_context_and_selection(suppression_scene):
    scene = suppression_scene
    db = scene['db']
    db.add(BroadcastEnrollment(profile_id=200, study_group_id=scene['groups'][1], source_sha256='a'*64))
    await db.commit()
    db.expire_all()
    items = [{'type': 'study_group', 'ids': [gid]} for gid in reversed(scene['groups'])]
    items += items * 3
    for scope in (ActorScope(institute_wide=True), ActorScope(group_ids={scene['groups'][0]})):
        expected = await ReferenceAudience(db).resolve(items, scope)
        actual = await AudienceService(db).resolve(items, scope)
        assert actual == expected
