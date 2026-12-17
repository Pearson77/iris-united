"""Read-only academic views. Workbook bytes are only fetched by authorized export."""
from __future__ import annotations

import logging
import httpx
from sqlalchemy import select, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from src.config import get_settings
from src.db.models import AcademicGroupReport, AcademicStudentMetric, StudyGroupCloudFolder, Profile, StudyGroup, BroadcastEnrollment, ProfileAlias, profile_channel_column
from src.services.academic_import import norm

logger = logging.getLogger(__name__)
METHODOLOGY = {
    "attendance_percent": "Среднее арифметическое числовых процентов посещаемости по дисциплинам. Дисциплина исключается целиком, если по всей группе все значения нулевые или отсутствуют. Личный ноль по остальным дисциплинам учитывается; пропуски не учитываются. Вес дисциплин одинаковый, число занятий не используется. Округление до 2 знаков.",
    "attendance_points": "Среднее арифметическое числовых баллов за посещение из успешно выгруженных БРС дисциплин. Нули учитываются, отсутствующие значения и невыгруженные дисциплины исключаются. Исходные баллы не пересчитываются в другую шкалу; в текущих отчётах максимум по дисциплине — 20. Округление до 2 знаков.",
    "average_brs": "Среднее арифметическое числовых общих баллов БРС (максимум 120 по дисциплине) из успешно выгруженных дисциплин. Нули учитываются, отсутствующие значения и невыгруженные дисциплины исключаются. Вес дисциплин одинаковый. Округление до 2 знаков. При отсутствии БРС — нет данных, а не ноль.",
}


async def initiative_totals(profile_ids: list[int]) -> dict[int, float] | None:
    if not profile_ids:
        return {}
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(1.0, connect=0.3)) as client:
            response = await client.post(settings.proactive_service_internal_url.rstrip('/') + '/internal/students/initiative-summary',
                headers={'X-Internal-Token': settings.internal_service_token}, json={'profile_ids': profile_ids})
            response.raise_for_status()
            payload = response.json()
            return {int(x['profile_id']): float(x['earned']) for x in payload['items']}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        logger.warning('Initiative summary temporarily unavailable')
        return None


def metric_payload(metric, report, title):
    return {'attendance_percent': metric.attendance_percent, 'attendance_points': metric.attendance_points,
        'average_brs': metric.average_brs, 'report_date': report.report_date.isoformat(),
        'study_group_id': metric.study_group_id, 'study_group_title': title,
        'coverage': report.details}


async def metrics_for_profile(session: AsyncSession, profile_id: int):
    # An old measurement must not follow a student into a different current group.
    verified = select(BroadcastEnrollment.profile_id).where(BroadcastEnrollment.profile_id == Profile.id,
        BroadcastEnrollment.study_group_id == AcademicStudentMetric.study_group_id).correlate(Profile, AcademicStudentMetric).exists()
    has_verified = select(BroadcastEnrollment.profile_id).where(BroadcastEnrollment.profile_id == Profile.id).correlate(Profile).exists()
    rows = (await session.execute(select(AcademicStudentMetric, AcademicGroupReport, StudyGroup.title)
        .join(AcademicGroupReport, AcademicGroupReport.study_group_id == AcademicStudentMetric.study_group_id)
        .join(StudyGroup, StudyGroup.id == AcademicStudentMetric.study_group_id)
        .join(Profile, Profile.id == AcademicStudentMetric.profile_id)
        .where(AcademicStudentMetric.profile_id == profile_id,
            AcademicGroupReport.report_date >= get_settings().academic_reports_not_before,
            or_(and_(Profile.broadcast_education_allowed.is_(True), verified),
                and_(~has_verified, Profile.study_group_id == AcademicStudentMetric.study_group_id)))
        .order_by(AcademicGroupReport.report_date.desc(), StudyGroup.title))).all()
    return [metric_payload(metric, report, title) for metric, report, title in rows]


async def profile_statistics(session: AsyncSession, profile_id: int):
    totals = await initiative_totals([profile_id])
    return {'items': await metrics_for_profile(session, profile_id), 'methodology': METHODOLOGY,
        'initiative_points': totals.get(profile_id) if totals is not None else None}


async def batch_profile_statistics(session: AsyncSession, people):
    """One metric query and one initiative RPC for an authorized page only.

    Keep the row's current education: measurements from a different enrollment
    must never be shown against its displayed group.
    """
    primary={p.id:p.study_group_id for p in people}
    if not primary:return {}
    verified=select(BroadcastEnrollment.profile_id).where(BroadcastEnrollment.profile_id==Profile.id,
        BroadcastEnrollment.study_group_id==AcademicStudentMetric.study_group_id).correlate(Profile,AcademicStudentMetric).exists()
    has_verified=select(BroadcastEnrollment.profile_id).where(BroadcastEnrollment.profile_id==Profile.id).correlate(Profile).exists()
    rows=(await session.execute(select(AcademicStudentMetric,AcademicGroupReport,StudyGroup.title)
        .join(AcademicGroupReport,AcademicGroupReport.study_group_id==AcademicStudentMetric.study_group_id)
        .join(StudyGroup,StudyGroup.id==AcademicStudentMetric.study_group_id)
        .join(Profile,Profile.id==AcademicStudentMetric.profile_id)
        .where(AcademicStudentMetric.profile_id.in_(primary),AcademicGroupReport.report_date>=get_settings().academic_reports_not_before,
            or_(and_(Profile.broadcast_education_allowed.is_(True),verified),
                and_(~has_verified,Profile.study_group_id==AcademicStudentMetric.study_group_id)))
        .order_by(AcademicGroupReport.report_date.desc(),StudyGroup.title))).all()
    metrics={}
    for metric,report,title in rows:
        if metric.study_group_id==primary.get(metric.profile_id)and metric.profile_id not in metrics:
            metrics[metric.profile_id]=metric_payload(metric,report,title)
    totals=await initiative_totals(list(primary))
    return {pid:{'metrics':metrics.get(pid),'initiative_points':totals.get(pid)if totals is not None else None}for pid in primary}


async def group_statistics(session: AsyncSession, group):
    verified = select(BroadcastEnrollment.profile_id).where(BroadcastEnrollment.profile_id == Profile.id,
        BroadcastEnrollment.study_group_id == group.id).correlate(Profile).exists()
    has_verified = select(BroadcastEnrollment.profile_id).where(BroadcastEnrollment.profile_id == Profile.id).correlate(Profile).exists()
    aliases = select(ProfileAlias.profile_id)
    people = (await session.execute(select(Profile.id, Profile.full_name, verified.label('verified')).where(Profile.is_active.is_(True), ~Profile.id.in_(aliases),
        or_(and_(Profile.broadcast_education_allowed.is_(True), verified),
            and_(~has_verified, Profile.study_group_id == group.id)))
        .order_by(Profile.full_name, Profile.id))).all()
    # Apply the same verified-first identity tier as the importer: stale legacy
    # duplicate cards must not appear as additional members beside a verified FIO.
    verified_names = {norm(p.full_name) for p in people if p.verified}
    people = [p for p in people if p.verified or norm(p.full_name) not in verified_names]
    metrics = {x.profile_id: x for x in (await session.scalars(select(AcademicStudentMetric)
        .where(AcademicStudentMetric.study_group_id == group.id))).all()}
    report = await session.get(AcademicGroupReport, group.id)
    if report is not None and report.report_date < get_settings().academic_reports_not_before:
        report = None
    folder = await session.get(StudyGroupCloudFolder, group.id)
    totals = await initiative_totals([p.id for p in people])
    return {'items': [{'profile_id': p.id, 'full_name': p.full_name,
        'metrics': metric_payload(metrics[p.id], report, group.title) if p.id in metrics and report else None,
        'initiative_points': totals.get(p.id) if totals is not None else None} for p in people],
        'report': {'report_date': report.report_date.isoformat(), 'source_name': report.source_name} if report else None,
        'cloud_folder_url': folder.cloud_folder_url if folder else '',
        'report_folder_url': folder.report_folder_url if folder else '', 'methodology': METHODOLOGY}


async def messenger_statistics(session: AsyncSession, channel: str, user_id: int):
    from src.services.messenger_identity import resolve_messenger_identity
    from src.db.models import ApprovedSecondaryMessengerBinding
    column = getattr(Profile, profile_channel_column(channel))
    # Ordinary personal-statistics requests stay scalar: do not load the many
    # Profile selectin relationships just to read a name and the current metrics.
    row = (await session.execute(select(Profile.id, Profile.full_name, Profile.is_active,
        ProfileAlias.profile_id.label('alias_id'),
        ApprovedSecondaryMessengerBinding.owner_profile_id.label('binding_id'))
        .outerjoin(ProfileAlias, ProfileAlias.profile_id == Profile.id)
        .outerjoin(ApprovedSecondaryMessengerBinding, and_(
            ApprovedSecondaryMessengerBinding.owner_profile_id == Profile.id,
            ApprovedSecondaryMessengerBinding.channel == channel))
        .where(column == user_id))).one_or_none()
    if row is None:
        return {'registered': False, 'profile_id': None, 'full_name': '', 'items': [], 'methodology': METHODOLOGY}
    if row.alias_id is not None or row.binding_id is not None:
        identity = await resolve_messenger_identity(session, channel, user_id)
        profile = identity.profile if identity is not None else None
    else:
        profile = row
    if profile is None or not profile.is_active:
        return {'registered': False, 'profile_id': None, 'full_name': '', 'items': [], 'methodology': METHODOLOGY}
    return {'registered': True, 'profile_id': profile.id, 'full_name': profile.full_name,
        'items': await metrics_for_profile(session, profile.id), 'methodology': METHODOLOGY}
