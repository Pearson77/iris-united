"""One read-only interpretation of factual participants for all group reports.

Unmatched names from a memo remain evidence of attendance, without inventing an
identity or awarding initiative points. Prepared student selections never enter
this function: callers pass actual EventParticipants only.
"""
from collections.abc import Mapping
from src.db.models import RESOLVED_MATCH_STATUSES
from src.services.participant_group_override import effective_group, effective_name


def normalized_name(value):
    return ' '.join(str(value or '').casefold().replace('ё','е').split())


def actual_attendance(rows):
    def value(row,key,default=None):
        return row.get(key,default)if isinstance(row,Mapping)else getattr(row,key,default)
    known={};unknown={}
    placeholders={'','фио','не определен','неизвестно','нет данных','н/д','студент','неизвестный студент'}
    for occurrence,row in enumerate(rows):
        group=effective_group(row)
        gid=group['id']
        if not isinstance(gid,int)or isinstance(gid,bool)or gid<=0:continue
        pid=value(row,'profile_id');eid=value(row,'event_id',0)or 0
        name=effective_name(row).strip()
        item={'event_id':eid,'profile_id':pid,'full_name':name,'study_group_id':gid,
              'study_group_title':group['title']}
        status=value(row,'match_status')
        resolved=status in RESOLVED_MATCH_STATUSES or(status is None and value(row,'is_resolved')is True)
        if isinstance(pid,int)and not isinstance(pid,bool)and pid>0 and resolved:
            key=(eid,gid,pid)
            if key not in known or name<known[key]['full_name']:known[key]=item
        elif pid is None:
            normalized=normalized_name(name)
            if normalized in placeholders or not any(c.isalpha()for c in name):continue
            participant_id=value(row,'id')
            # Same FIO/group is not identity proof: genuine homonyms survive.
            key=(eid,gid,('participant',participant_id) if type(participant_id)is int and participant_id>0 else ('occurrence',occurrence))
            if key not in unknown or name<unknown[key]['full_name']:unknown[key]=item
    result=[*known.values(),*unknown.values()]
    return sorted(result,key=lambda r:(r['event_id'],r['study_group_id'],normalized_name(r['full_name']),r['profile_id']or 0))
