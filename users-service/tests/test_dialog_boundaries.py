import pytest
from src.services.access_boundaries import bounded_permissions
from src.permissions.catalog import closure

@pytest.mark.parametrize('role',['educational_work_responsible','department_head','deputy_department_head','academic_department_head','academic_acting_department_head'])
def test_department_view_is_granted(role):
 assert 'dialogs.view.unit'in closure(bounded_permissions(set(),{role}))
@pytest.mark.parametrize('role',['educational_work_responsible','teacher','curator','department_head'])
def test_stale_global_dialog_grants_clamped(role):
 c=closure(bounded_permissions({'dialogs.view.global','dialogs.write.global'},{role}))
 assert 'dialogs.view.global'not in c and 'dialogs.write.global'not in c

def test_ovr_can_reply_in_own_student_scope():
 c=closure(bounded_permissions(set(),{'educational_work_responsible'}))
 assert 'dialogs.view.unit'in c and 'dialogs.write.unit'in c

def test_head_existing_write_preserved():
 c=closure(bounded_permissions({'dialogs.write.unit'},{'department_head'}))
 assert 'dialogs.write.unit'in c and 'dialogs.view.unit'in c

def test_admin_global_preserved():
 assert 'dialogs.write.global'in bounded_permissions({'system.admin','dialogs.write.global'},{'admin'})

@pytest.mark.parametrize('role',['teacher','curator'])
def test_ordinary_stale_unit_dialog_grants_cannot_bypass(role):
 c=closure(bounded_permissions({'dialogs.view.unit','dialogs.write.unit'},{role}))
 assert 'dialogs.view.unit'not in c and 'dialogs.write.unit'not in c
