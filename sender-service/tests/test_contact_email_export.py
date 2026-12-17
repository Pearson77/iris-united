from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile
import xml.etree.ElementTree as ET
import pytest
from src.services.broadcast_service import BroadcastService
from src.services.contact_email import email_kind


@pytest.mark.asyncio
async def test_button_export_separates_university_and_personal_mail():
    service = object.__new__(BroadcastService)
    service.get = AsyncMock(return_value={'id': 259, 'title': 'Опрос'})
    service.delivery_plan = AsyncMock(return_value={'items': []})
    service.button_responses = AsyncMock(return_value=[{'recipient_profile_id': 123, 'recipient_kind': 'student', 'button_text': 'Прошёл'}])
    service.users_client = SimpleNamespace(profile_export_details=AsyncMock(return_value={123: {
        'full_name': 'Иванов Иван Иванович', 'contacts': [
            {'type': 'email', 'value': 'personal@gmail.com', 'email_kind': 'personal'},
            {'type': 'email', 'value': 'student@edu.mirea.ru', 'email_kind': 'work'},
            {'type': 'email', 'value': 'STAFF@MIREA.RU'},
            {'type': 'email', 'value': 'old@EDU.MIREA.RU'},
            {'type': 'email', 'value': 'spoof@edu.mirea.ru.evil.test'},
            {'type': 'phone', 'value': '+79990000000'},
        ]}}))
    _, content = await service.build_export(259, actor_id=185)
    with ZipFile(BytesIO(content)) as package:
        root = ET.fromstring(package.read('xl/worksheets/sheet3.xml'))
    ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    cells = {c.get('r'): ''.join(c.itertext()) for c in root.findall('.//s:row[@r="2"]/s:c', ns)}
    assert cells['H2'] == 'personal@gmail.com; spoof@edu.mirea.ru.evil.test'
    assert cells['I2'] == 'student@edu.mirea.ru; STAFF@MIREA.RU; old@EDU.MIREA.RU'
    assert email_kind({'type': 'phone', 'value': 'student@edu.mirea.ru'}) is None
