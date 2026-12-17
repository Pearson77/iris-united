from sqlalchemy import select
from src.db.models import StaffAppointment, Subdivision


async def appointment_refs(session, profile_ids):
    result = {}
    if not profile_ids:
        return result
    rows = await session.execute(select(StaffAppointment, Subdivision)
        .join(Subdivision, Subdivision.id == StaffAppointment.subdivision_id)
        .where(StaffAppointment.profile_id.in_(profile_ids))
        .order_by(Subdivision.name, StaffAppointment.position, StaffAppointment.id))
    for appointment, unit in rows:
        result.setdefault(appointment.profile_id, []).append({
            "subdivision_id": unit.id, "subdivision_name": unit.name,
            "subdivision_type": unit.type, "position": appointment.position,
        })
    return result
