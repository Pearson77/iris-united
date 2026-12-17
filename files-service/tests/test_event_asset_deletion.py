import httpx
import pytest
from src.main import app
from src.repositories.nextcloud_storage import NextCloudStorage
from tests.test_internal_api import store
from tests.test_nextcloud_storage import FakeDav

@pytest.fixture
def cloud_fixture(client,monkeypatch):
    dav=FakeDav()
    app.state.nextcloud_storage=NextCloudStorage(base_url='https://cloud.mirea.ru',username='zuev',
        app_password='test',root_path='ИРИП',client=httpx.AsyncClient(transport=httpx.MockTransport(dav.handler)))
    monkeypatch.setenv('FILES_NEXTCLOUD_CATEGORIES','event,event_official')
    return dav

def put(client,folder,**extra):
    result=store(client,name='order.pdf',content=b'file',category='event',folder=folder,owner_service='events',**extra)
    assert result.status_code==201,result.text
    return result.json()

def remove(client,folder,ids=()):
    return client.request('DELETE','/internal/files/event-assets',json={'folder':folder,'file_ids':list(ids)})

def test_delete_removes_entire_event_folder_registry_and_invalidates_cache(client,cloud_fixture):
    dav=cloud_fixture;folder='НЭ/2611 Экскурсия'
    target=put(client,folder)
    sibling=put(client,'НЭ/2611 Другая экскурсия')
    dav.files['ИРИП/'+folder+'/Вложено вручную.txt']=b'manual'
    assert remove(client,folder,[target['id']]).json()=={'status':'deleted','files_deleted':1}
    assert client.get(f"/internal/files/{target['id']}").status_code==404
    assert client.get(f"/internal/files/{sibling['id']}").status_code==200
    assert not any(path.startswith('ИРИП/'+folder+'/') for path in dav.files)
    assert remove(client,folder,[target['id']]).status_code==200
    assert client.post('/internal/files/folders',json={'folder':folder}).status_code==201
    assert 'ИРИП/'+folder in dav.folders

@pytest.mark.parametrize('folder',['НЭ','ИРИП','../НЭ/2611 Тест','НЭ/../2611 Тест','НЭ/2611 Тест/вложенная','/НЭ/2611 Тест','НЭ/2611 Тест/'])
def test_rejects_root_department_and_noncanonical_paths_before_cloud_io(client,cloud_fixture,folder):
    assert remove(client,folder).status_code==502
    assert not cloud_fixture.calls

def test_cloud_failure_preserves_registry_and_files(client,cloud_fixture):
    dav=cloud_fixture;folder='НЭ/2611 Тест';target=put(client,folder)
    def fail_delete(request):
        return httpx.Response(503) if request.method=='DELETE' else dav.handler(request)
    app.state.nextcloud_storage._client=httpx.AsyncClient(transport=httpx.MockTransport(fail_delete))
    assert remove(client,folder,[target['id']]).status_code==502
    assert client.get(f"/internal/files/{target['id']}").status_code==200
    assert 'ИРИП/'+target['object_key'] in dav.files

def test_cannot_delete_files_from_another_service_or_directory(client,cloud_fixture):
    other=store(client,category='event',folder='НЭ/2611 Тест',owner_service='sender').json()
    assert remove(client,'НЭ/2611 Тест',[other['id']]).status_code==502
    assert not any(method=='DELETE' for method,_ in cloud_fixture.calls)
    assert client.get(f"/internal/files/{other['id']}").status_code==200

def test_cannot_delete_a_file_outside_target_directory(client,cloud_fixture):
    other=put(client,'НЭ/2611 Другое')
    assert remove(client,'НЭ/2611 Тест',[other['id']]).status_code==502
    assert not any(method=='DELETE' for method,_ in cloud_fixture.calls)

def test_deletion_requires_internal_token(client,monkeypatch):
    monkeypatch.setenv('INTERNAL_SERVICE_TOKEN','private')
    assert remove(client,'НЭ/2611 Тест').status_code==403
