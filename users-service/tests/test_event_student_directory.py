import pytest
from src.db.models import Subdivision,Direction,StudyGroup,ProfileAlias,BroadcastEnrollment,STUDENT_ROLE
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.api.routers.internal import EventStudentDirectoryIn,event_student_directory
from src.services.event_student_directory import natural_key


async def seed(s):
    roles=RoleRepository(s);await roles.ensure_seed();role=await roles.get_by_code(STUDENT_ROLE)
    d=Subdivision(name="Кафедра наноэлектроники",short_name="НЭ",slug="ne",type="department");s.add(d);await s.flush()
    direction=Direction(name="Electronics",slug="dir",subdivision_id=d.id);s.add(direction);await s.flush()
    groups=[]
    for n,level in [(10,"bachelor"),(2,"specialist"),(3,"master")]:
        g=StudyGroup(title=f"А-{n}",slug=f"g{n}",direction_id=direction.id,course=1,education_level=level);s.add(g);await s.flush();groups.append(g)
    repo=ProfileRepository(s);people=[]
    for idx,name in enumerate(["Яковлев Иван","Елкин Антон","Ёлкин Борис","Скрытый Студент"]):
        p=await repo.create(full_name=name,study_group_id=groups[0].id);await repo.set_roles(p,[role.id]);people.append(p)
    people[-1].is_active=False
    alias=await repo.create(full_name="Дубль Студента",study_group_id=groups[0].id);await repo.set_roles(alias,[role.id]);s.add(ProfileAlias(profile_id=alias.id,canonical_profile_id=people[0].id))
    s.add(BroadcastEnrollment(profile_id=people[0].id,study_group_id=groups[1].id,source_sha256="a"*64))
    s.add(BroadcastEnrollment(profile_id=people[1].id,study_group_id=groups[2].id,source_sha256="not-verified"))
    await s.flush()
    return people,groups,d


@pytest.mark.asyncio
async def test_actual_facets_canonical_directory_has_no_contacts(db_session):
    people,groups,d=await seed(db_session)
    result=await event_student_directory(EventStudentDirectoryIn(action="catalog"),session=db_session)
    assert {x["id"] for x in result["groups"]}=={groups[0].id,groups[1].id}
    rows=await event_student_directory(EventStudentDirectoryIn(action="candidates"),session=db_session)
    assert rows["total"]==4
    assert {x["profile_id"] for x in rows["items"]}=={p.id for p in people[:3]}
    assert all("email" not in x and "phone" not in x and "max_user_id" not in x for x in rows["items"])


@pytest.mark.asyncio
async def test_selected_pair_sort_is_not_profile_only(db_session):
    people,groups,d=await seed(db_session)
    query=EventStudentDirectoryIn(action="candidates",sort="selected",order="desc",page_size=1,selected_rows=[{"profile_id":people[0].id,"study_group_id":groups[1].id}])
    result=await event_student_directory(query,session=db_session)
    assert [(x["profile_id"],x["study_group_id"]) for x in result["items"]]==[(people[0].id,groups[1].id)]
    query.page=2
    result=await event_student_directory(query,session=db_session)
    assert result["items"][0]["study_group_id"]!=groups[1].id


@pytest.mark.asyncio
async def test_compound_course_and_global_natural_group_pages(db_session):
    people,groups,d=await seed(db_session)
    result=await event_student_directory(EventStudentDirectoryIn(action="candidates",courses=["specialist:1"]),session=db_session)
    assert result["total"]==1 and result["items"][0]["study_group_id"]==groups[1].id
    result=await event_student_directory(EventStudentDirectoryIn(action="candidates",sort="group",page_size=1),session=db_session)
    assert result["items"][0]["study_group_title"]=="А-2"
    result=await event_student_directory(EventStudentDirectoryIn(action="candidates",sort="group",page_size=1,page=2),session=db_session)
    assert result["items"][0]["study_group_title"]=="А-10"


@pytest.mark.asyncio
async def test_save_resolution_requires_exact_verified_education(db_session):
    people,groups,d=await seed(db_session)
    rows=[{"profile_id":people[0].id,"study_group_id":groups[1].id},{"profile_id":people[1].id,"study_group_id":groups[2].id}]
    result=await event_student_directory(EventStudentDirectoryIn(action="resolve",rows=rows),session=db_session)
    assert len(result["items"])==1 and result["invalid"]==[rows[1]]


def test_natural_key_russian_case_and_yo():
    assert natural_key("ЁЛКИН А-2")==natural_key("елкин а-2")
    assert natural_key("А-2")<natural_key("А-10")


@pytest.mark.asyncio
async def test_global_russian_name_sort_is_stable_across_pages(db_session):
    await seed(db_session)
    # PostgreSQL lower() is Unicode; supply that contract to SQLite test dialect.
    conn=await db_session.connection()
    await conn.run_sync(lambda c:c.connection.dbapi_connection.create_function("lower",1,lambda x:x.casefold() if x else x))
    pages=[]
    for page in [1,2]:
        result=await event_student_directory(EventStudentDirectoryIn(action="candidates",sort="full_name",page=page,page_size=1),session=db_session)
        pages.append(result["items"][0]["full_name"])
    assert pages==["Елкин Антон","Ёлкин Борис"]
