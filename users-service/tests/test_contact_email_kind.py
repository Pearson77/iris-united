import pytest
from sqlalchemy import text
from src.db.models import Contact
from src.api.serialization import contact_refs
from types import SimpleNamespace


@pytest.mark.asyncio
async def test_database_classifies_existing_and_future_writes(db_session):
    rows = [Contact(type='email', value=value) for value in [
        'student@edu.mirea.ru', 'staff@mirea.ru', ' STUDENT@EDU.MIREA.RU ',
        'personal@gmail.com', 'spoof@notedu.mirea.ru', 'spoof@edu.mirea.ru.evil.test']]
    rows.append(Contact(type='phone', value='+79990000000'))
    db_session.add_all(rows)
    await db_session.flush()
    assert [c.email_kind for c in rows] == ['work', 'work', 'work', 'personal', 'personal', 'personal', None]
    # Raw import SQL also receives a classification without ORM callbacks.
    await db_session.execute(text("UPDATE contacts SET value='new@edu.mirea.ru' WHERE id=:id"), {'id': rows[3].id})
    await db_session.refresh(rows[3])
    assert rows[3].email_kind == 'work'
    refs = contact_refs(SimpleNamespace(contact_links=[SimpleNamespace(contact=c) for c in rows]))
    assert refs[0]['type'] == 'email' and refs[0]['email_kind'] == 'work'
    assert 'email_kind' not in refs[-1]
