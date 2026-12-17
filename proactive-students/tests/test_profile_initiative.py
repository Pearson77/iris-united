from src.api_serialization import transaction_source_url
from tests.conftest import TEACHER, STUDENT


def test_known_sources_are_canonical_and_arbitrary_links_are_rejected():
    assert transaction_source_url('event','13') == '/events/13'
    assert transaction_source_url('survey','broadcast:259') == '/communications/broadcasts/259'
    assert transaction_source_url('achievement','22') == '/proactive/achievements/22'
    assert transaction_source_url('survey','https://evil.test') == ''


def test_summary_zero_and_report_permissions(client, semester):
    result=client.post('/students/summary', json={'profile_ids':[11,11,12]}, headers=TEACHER)
    assert result.status_code == 200
    assert result.json()['items'] == [{'profile_id':11,'earned':0},{'profile_id':12,'earned':0}]
    assert client.post('/students/summary',json={'profile_ids':[11]},headers=STUDENT).status_code == 403
