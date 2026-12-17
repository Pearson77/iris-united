"""Institute curator report, separately authorized from profiles and group editing."""
from fastapi import APIRouter, Depends
from src.api.dependencies import get_authorization_context, get_db_session
from src.services.institute_curator_work import CuratorWorkQuery, CuratorWorkCard, allowed, query_work, work_card, export_work

router = APIRouter(prefix='/event-curator-work', tags=['event-curator-work'])


@router.get('/access')
async def curator_work_access(session=Depends(get_db_session), context=Depends(get_authorization_context)):
    return {'allowed': await allowed(session, context)}


@router.post('/query')
async def curator_work_query(body: CuratorWorkQuery, session=Depends(get_db_session),
                             context=Depends(get_authorization_context)):
    return await query_work(session, context, body)


@router.post('/card')
async def curator_work_card(body: CuratorWorkCard, session=Depends(get_db_session),
                            context=Depends(get_authorization_context)):
    return await work_card(session, context, body)


@router.post('/export')
async def curator_work_export(body:CuratorWorkQuery,session=Depends(get_db_session),
                              context=Depends(get_authorization_context)):
    return await export_work(session,context,body)
