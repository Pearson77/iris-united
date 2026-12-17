"""Monthly accepted-event report: one row for every recorded participant."""
from io import BytesIO
from src.services.official_report_completeness import participant_exclusion_reasons, order_document_name
from src.services.participant_group_override import effective_group, effective_name
import math
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

HEADERS = [
    '№','Название программы/проекта/мероприятия',
    'Дата окончания мероприятия\n(указывается только последняя дата)',
    'ФИО студента, принявшего участие в мероприятии','Учебная группа студента из графы 4',
    'Место прохождения программы/проекта/мероприятия','Номер приказа (распорядительного документа)',
    'Дата приказа (распорядительного документа)','Наименование приказа (распорядительного документа)',
    'Ссылка на папку мероприятия с отчетными документами','Новость на сайте РТУ МИРЭА']
WIDTHS = [4.285,38.285,20.14,41.425,25.285,36.14,29.14,25.285,102.855,69,113.14]

def rows_for(events, *, unique_only=False):
    rows=[]
    seen_profiles=set()
    for event in sorted(events,key=lambda e:(e.held_on,e.title,e.id)):
        order=event.latest_documents.get('order')
        draft=event.latest_documents.get('order_draft')
        title=order_document_name(order) or (draft.doc_title if draft else '')
        for person in sorted(event.participants,key=lambda p:(p.row_number,p.id)):
            if participant_exclusion_reasons(person):continue
            if unique_only and getattr(person, 'is_resolved', False) and person.profile_id:
                if person.profile_id in seen_profiles:continue
                seen_profiles.add(person.profile_id)
            rows.append([len(rows)+1,event.title,event.held_on,effective_name(person),effective_group(person)["title"],
                         event.venue,order.doc_number if order else '',order.doc_date if order else None,
                         title,event.cloud_folder_url,event.news_url])
    return rows

def build_monthly(events, *, unique_only=False):
    rows=rows_for(events, unique_only=unique_only)
    book=Workbook(); sheet=book.active; sheet.title='Лист1'
    sheet.append(HEADERS); sheet.append(list(range(1,12)))
    for values in rows:
        sheet.append(values)
    side=Side(style='thin',color='000000')
    for column,width in enumerate(WIDTHS,1):
        sheet.column_dimensions[get_column_letter(column)].width=width
    sheet.row_dimensions[1].height=75
    for row in sheet.iter_rows():
        for cell in row:
            cell.font=Font(name='Calibri',size=11,bold=cell.row<=2)
            cell.alignment=Alignment(vertical='center',horizontal='center' if cell.row<=2 or cell.column in (1,3,5,7,8) else 'left',wrap_text=True)
            cell.border=Border(left=side,right=side,top=side,bottom=side)
            # Text from documents/participants must never become an Excel formula.
            if isinstance(cell.value,str):
                cell.data_type='s'
        if row[0].row>2:
            height=max(math.ceil(len(str(c.value or '')) / max(4,WIDTHS[c.column-1]-2)) for c in row)
            sheet.row_dimensions[row[0].row].height=max(30,15*height)
    for row in sheet.iter_rows(min_row=3):
        for col in (3,8):
            row[col-1].number_format='DD.MM.YYYY'
        for col in (10,11):
            c=row[col-1]
            if c.value and str(c.value).startswith('https://'):
                c.hyperlink=c.value
                c.font=Font(name='Calibri',size=11,color='0563C1',underline='single')
    sheet.freeze_panes='A3';sheet.auto_filter.ref=f'A2:K{max(sheet.max_row,2)}'
    sheet.print_title_rows='1:2';sheet.page_setup.orientation='landscape'
    sheet.page_setup.paperSize=sheet.PAPERSIZE_A3
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0
    output=BytesIO();book.save(output)
    return output.getvalue(),len(rows)
