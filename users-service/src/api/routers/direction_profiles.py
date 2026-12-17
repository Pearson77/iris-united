"""Official public academic catalogue for users with structure access."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_authorization_context, get_db_session
from src.db.models import CatalogDirection, Direction, DirectionProfile, StudyGroup
from src.services.policy import ACT_VIEW, RES_DIRECTIONS, AuthorizationContext, list_filter

router = APIRouter(prefix="/direction-profiles", tags=["direction-profiles"])


@router.get("")
async def list_direction_profiles(
    direction_code: str | None = None,
    session: AsyncSession = Depends(get_db_session),
    context: AuthorizationContext = Depends(get_authorization_context),
):
    scope = list_filter(context, RES_DIRECTIONS, ACT_VIEW)
    if scope is None:
        return {"items": []}
    offered_by_direction = select(Direction.catalog_profile_id).where(
        Direction.catalog_profile_id.is_not(None)
    )
    offered_by_group = select(StudyGroup.profile_id).join(
        Direction, StudyGroup.direction_id == Direction.id
    ).where(StudyGroup.profile_id.is_not(None))
    if not scope.everything:
        offered_by_direction = offered_by_direction.where(
            Direction.subdivision_id.in_(scope.subdivision_ids)
        )
        offered_by_group = offered_by_group.where(
            Direction.subdivision_id.in_(scope.subdivision_ids)
        )
    offered_ids = offered_by_direction.union(offered_by_group)
    query = (
        select(DirectionProfile, CatalogDirection.name)
        .join(CatalogDirection, DirectionProfile.direction_code == CatalogDirection.code)
        .where(DirectionProfile.id.in_(offered_ids))
        .order_by(DirectionProfile.direction_code, DirectionProfile.name)
    )
    if direction_code:
        query = query.where(DirectionProfile.direction_code == direction_code)
    rows = (await session.execute(query)).all()
    return {"items": [
        {"id": profile.id, "source_id": profile.source_id,
         "name": profile.name, "direction_code": profile.direction_code,
         "direction_name": direction_name,
         "education_level_id": profile.education_level_id}
        for profile, direction_name in rows
    ]}
