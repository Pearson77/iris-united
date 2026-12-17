"""Extract the heading from a DOCX/PDF text layer. Never invent a missing heading."""
import re
from io import BytesIO
from zipfile import ZipFile
import xml.etree.ElementTree as ET


def extract_order_title(content: bytes, filename: str) -> str:
    try:
        if filename.lower().endswith('.docx'):
            with ZipFile(BytesIO(content)) as z:
                root=ET.fromstring(z.read('word/document.xml'))
                text='\n'.join(''.join(p.itertext()) for p in root.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p'))
        elif filename.lower().endswith('.pdf'):
            import pymupdf
            with pymupdf.open(stream=content,filetype='pdf') as pdf:
                text=pdf[0].get_text() if len(pdf) else ''
        else:
            return ''
    except Exception:
        return ''
    lines=[re.sub(r'\s+',' ',l).strip() for l in text.splitlines() if l.strip()]
    for i,line in enumerate(lines):
        if not re.match(r'^Об?\s+(?:организац|проведен|участ|направлен)',line,re.I):
            continue
        heading=[]
        for candidate in lines[i:i+12]:
            if heading and (re.match(r'^\d+[.)]\s|^(?:В целях|В соответствии|В связи|ПРИКАЗЫВАЮ|ОБЯЗЫВАЮ|Директор|Проректор)\b',candidate,re.I)):
                break
            heading.append(candidate)
        return ' '.join(heading)[:4096]
    return ''
