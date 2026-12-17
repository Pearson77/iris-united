"""Reviewed demo cleanup: protect ordinary groups, shared staff and administrators."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("demo_cleanup", Path(__file__).parents[1]/"scripts/simplify_demo_structure.py")
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


def scene():
    units = [
        {"id":1,"name":"Администрация сайта","type":"administration","parent_id":None},
        {"id":2,"name":"Директорат","type":"administration","parent_id":1},
        {"id":3,"name":"Учебный отдел","type":"administration","parent_id":2},
        {"id":4,"name":"ИРИП","type":"unit","parent_id":2},
        {"id":5,"name":"Кафедра программирования","type":"department","parent_id":4},
        {"id":6,"name":"Базовая кафедра","type":"base_department","parent_id":4},
        {"id":7,"name":"Лаборатория","type":"laboratory","parent_id":5},
        {"id":8,"name":"Сектор кампуса","type":"unit","parent_id":3},
    ]
    directions = [{"id":10,"code":"09.03.02","subdivision_id":5,"catalog_profile_id":100},
                  {"id":11,"code":"1.3.8","subdivision_id":4,"catalog_profile_id":101},
                  {"id":12,"code":"5.8.7","subdivision_id":4,"catalog_profile_id":102}]
    catalog=[{"code":s} for s in ("09.03.02","1.3.8","5.8.7","2.2.13")]
    programs=[{"id":100,"direction_code":"09.03.02"},{"id":101,"direction_code":"1.3.8"},{"id":102,"direction_code":"5.8.7"}]
    groups=[{"id":20,"title":"ИКБО-01-26","education_level":"bachelor","direction_id":10,"subdivision_id":None,"profile_id":100},
            {"id":21,"title":"ТФАО-01-26","education_level":"","direction_id":11,"subdivision_id":4,"profile_id":101},
            {"id":22,"title":"ТФАО-02-26","education_level":"","direction_id":12,"subdivision_id":4,"profile_id":102}]
    people=[{"id":i,"study_group_id":g} for i,g in ((1,None),(30,20),(31,21),(32,None),(33,None),(34,None),(35,None))]
    memberships=[{"profile_id":32,"subdivision_id":6},{"profile_id":33,"subdivision_id":8},{"profile_id":35,"subdivision_id":7}]
    curators=[{"profile_id":34,"study_group_id":21},{"profile_id":35,"study_group_id":20},{"profile_id":35,"study_group_id":21}]
    return units,directions,catalog,programs,groups,people,memberships,curators,{1}


def test_only_ordinary_departments_and_three_admin_units_remain():
    plan=cleanup.make_plan(*scene())
    assert plan['retained_subdivision_ids']==[1,2,3,5]
    assert plan['parent_updates']==[{"id":5,"parent_id":2}]
    assert plan['office_child_ids']==[8]
    assert plan['office_transfer_profile_ids']==[33]


def test_remove_all_scientific_specialties_not_only_codes_starting_with_two():
    plan=cleanup.make_plan(*scene())
    assert plan['removed_catalog_codes']==['1.3.8','2.2.13','5.8.7']
    assert plan['removed_direction_ids']==[11,12]
    assert [g['id'] for g in plan['removed_groups']]==[21,22]
    assert plan['remaining']['groups']==1


def test_remove_postgraduate_students_and_unassigned_curators_but_keep_shared_staff():
    plan=cleanup.make_plan(*scene())
    assert plan['removed_profile_ids']==[31,32,34]
    assert plan['removed_student_count']==1
    assert plan['postgraduate_group_count']==2
    assert 1 not in plan['removed_profile_ids']
    assert 33 not in plan['removed_profile_ids']  # sector staff moves to academic office
    assert 35 not in plan['removed_profile_ids']  # curator still has a retained group


def test_ao_detection_does_not_depend_on_empty_or_wrong_education_level():
    assert cleanup.postgraduate_group({'title':'ТФАО–01–26','education_level':''})
    assert cleanup.postgraduate_group({'title':'ABAO-01-26','education_level':'bachelor'})
    assert cleanup.postgraduate_group({'title':'OTHER','education_level':'postgraduate'})
    assert not cleanup.postgraduate_group({'title':'ИКБО-01-26','education_level':'bachelor'})


def test_missing_administrative_unit_aborts_cleanup():
    data=list(scene())
    data[0]=[u for u in data[0] if u['id']!=3]
    try:
        cleanup.make_plan(*data)
    except ValueError as error:
        assert 'three administrative' in str(error)
    else:
        raise AssertionError('Missing academic office must not be accepted')


def test_irip_direction_without_code_and_other_unit_groups_are_also_removed():
    data=list(scene())
    data[1].append({"id":13,"code":"","subdivision_id":4,"catalog_profile_id":None})
    data[4].append({"id":23,"title":"ТЭАО-01-26","education_level":"","direction_id":13,"subdivision_id":None,"profile_id":None})
    data[0].append({"id":9,"name":"Институт дополнительного образования","type":"unit","parent_id":None})
    data[1].append({"id":14,"code":"","subdivision_id":9,"catalog_profile_id":None})
    data[4].append({"id":24,"title":"РЭП-01-26","education_level":"","direction_id":14,"subdivision_id":None,"profile_id":None})
    plan=cleanup.make_plan(*data)
    assert plan['removed_direction_ids']==[11,12,13,14]
    assert [g['id'] for g in plan['removed_groups']]==[21,22,23,24]
    assert plan['remaining']['groups']==1
