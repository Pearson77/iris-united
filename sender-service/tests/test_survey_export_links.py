from io import BytesIO
from zipfile import ZipFile
import xml.etree.ElementTree as ET
from src.services.xlsx_export import build_xlsx, profile_hyperlinks


def test_export_creates_real_card_links_without_interpreting_formulas():
    data=build_xlsx([('Ответы',['ФИО','Профиль'],[['=HYPERLINK("https://evil.test")','https://irip24.ru/structure/students/6608']])])
    data=profile_hyperlinks(data,1,{'B2':'https://irip24.ru/structure/students/6608','B3':'javascript:evil()'})
    with ZipFile(BytesIO(data)) as package:
        xml=ET.fromstring(package.read('xl/worksheets/sheet1.xml'))
        ns={'x':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        assert xml.findall('.//x:f',ns)==[]
        assert len(xml.findall('.//x:hyperlink',ns))==1
        links=ET.fromstring(package.read('xl/worksheets/_rels/sheet1.xml.rels'))
        assert len(links)==1 and links[0].get('Target')=='https://irip24.ru/structure/students/6608'
