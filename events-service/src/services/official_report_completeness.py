"""Mandatory event metadata and individually complete official participant rows."""
from datetime import date
import re
from urllib.parse import urlsplit
from src.api_serialization import document_url
from src.services.participant_group_override import effective_group, effective_name

EMPTY={'','-','—','нет данных','н/д','неизвестно','не указано','не указана','none','null','tbd','...'}

def meaningful(value):
    text=' '.join(str(value or '').split())
    return bool(text.casefold() not in EMPTY and not re.fullmatch(r'[_*?\s]+',text)
                and not any(ord(c)<32 for c in str(value or '')))

def web_url(value):
    try:
        p=urlsplit(str(value or ''))
        return p.scheme in {'http','https'} and bool(p.hostname) and not p.username and not p.password
    except (TypeError,ValueError): return False

def full_name(value):
    parts=str(value or '').strip().split()
    return (meaningful(value) and len(parts)>=2 and all(len(p)>1 and re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*",p) for p in parts))

def group_title(value):
    return meaningful(value) and not any(c in str(value)for c in '*_?')

def order_document_name(order):
    """Confirmed document kind is a designation, never an invented subject."""
    if order is None:
        return ''
    title = getattr(order, 'doc_title', '')
    if meaningful(title):
        return str(title).strip()
    if (getattr(order, 'requisites_confirmed', False) is not True
            or not meaningful(getattr(order, 'doc_number', ''))
            or not isinstance(getattr(order, 'doc_date', None), date)):
        return ''
    return {'directive': 'Распоряжение', 'decree': 'Приказ'}.get(getattr(order, 'order_type', None), '')


def reporting_document_urls(event):
    from src.services.reporting_evidence_confirmation import valid_markers
    from src.services.documentary_evidence_application import documentary_marker
    manual={d.id for d,_ in valid_markers(event)}
    result=[]
    for doc in event.documents:
        if not (doc.file_id or doc.cloud_url): continue
        pdf=(str(doc.content_type or '').split(';')[0].lower()=='application/pdf' or str(doc.file_name or '').lower().endswith('.pdf'))
        if not pdf: continue
        if doc.kind!='memo' and doc.id not in manual and documentary_marker(doc) is None: continue
        url=document_url(doc,absolute=True)
        if web_url(url): result.append(url)
    return list(dict.fromkeys(result))

def exclusion_reasons(event):
    reasons=[]
    if not meaningful(event.title): reasons.append('Не заполнено название мероприятия')
    if not isinstance(event.held_on,date): reasons.append('Не указана дата проведения')
    if not meaningful(event.venue): reasons.append('Не заполнено место проведения')
    order=event.latest_documents.get('order')
    if order is None or not order.has_requisites:
        reasons.append('Не подтверждены номер и дата распорядительного документа')
    else:
        if not meaningful(order_document_name(order)): reasons.append('Не заполнено наименование распорядительного документа')
        if not web_url(document_url(order,absolute=True)): reasons.append('Нет ссылки на файл распорядительного документа')
    if not web_url(event.cloud_folder_url): reasons.append('Нет ссылки на папку отчётных документов')
    if not reporting_document_urls(event): reasons.append('Нет ссылки на отчётный PDF-документ')
    if not web_url(event.news_url): reasons.append('Нет корректной ссылки на новость')
    if not event.participants: reasons.append('Нет списка участников')
    if event.participants and not any(not participant_exclusion_reasons(p) for p in event.participants):
        reasons.append('Нет участников с заполненными ФИО и учебной группой')
    return reasons

def partition_complete_events(events):
    included,excluded=[],[]
    for event in events:
        reasons=exclusion_reasons(event)
        if reasons: excluded.append({'event_id':event.id,'title':event.title,'reasons':reasons})
        else: included.append(event)
    return included,excluded


def participant_exclusion_reasons(person):
    reasons=[]
    if not full_name(effective_name(person)):reasons.append('Не указано полное ФИО')
    if not group_title(effective_group(person)['title']):reasons.append('Не указана учебная группа')
    return reasons


def excluded_participants(events):
    return [{'event_id':e.id,'event_title':e.title,'participant_id':p.id,'full_name':effective_name(p),'reasons':reasons}
            for e in events for p in e.participants if (reasons:=participant_exclusion_reasons(p))]
