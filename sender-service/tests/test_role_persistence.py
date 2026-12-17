import pytest
from sqlalchemy.orm.attributes import set_committed_value

from src.db.models import employee_roles
from src.repositories.role_repository import RoleRepository
from src.repositories.employee_repository import EmployeeRepository


class TestRoleRepository:

    @pytest.mark.asyncio
    async def test_create_and_get_role(self, db_session):
        repo = RoleRepository(db_session)
        role = await repo.create(name="Студент")
        assert role.id is not None
        assert role.name == "Студент"

        fetched = await repo.get_by_id(role.id)
        assert fetched is not None
        assert fetched.name == "Студент"

    @pytest.mark.asyncio
    async def test_get_by_name(self, db_session):
        repo = RoleRepository(db_session)
        await repo.create(name="Абитуриент")

        found = await repo.get_by_name("Абитуриент")
        assert found is not None
        assert found.name == "Абитуриент"

        not_found = await repo.get_by_name("NonExistent")
        assert not_found is None

    @pytest.mark.asyncio
    async def test_get_or_create_returns_existing(self, db_session):
        repo = RoleRepository(db_session)
        created = await repo.get_or_create(name="Сотрудник")
        same = await repo.get_or_create(name="Сотрудник")
        assert created.id == same.id

    @pytest.mark.asyncio
    async def test_list_roles(self, db_session):
        repo = RoleRepository(db_session)
        await repo.create(name="Z")
        await repo.create(name="A")
        roles = await repo.list()
        names = [r.name for r in roles]
        assert names == sorted(names)

    @pytest.mark.asyncio
    async def test_update_role(self, db_session):
        repo = RoleRepository(db_session)
        role = await repo.create(name="OldName")
        await repo.update(role, name="NewName")
        await db_session.commit()

        fetched = await repo.get_by_id(role.id)
        assert fetched is not None
        assert fetched.name == "NewName"

    @pytest.mark.asyncio
    async def test_delete_role(self, db_session):
        repo = RoleRepository(db_session)
        role = await repo.create(name="Temp")
        await repo.delete(role)
        await db_session.commit()

        fetched = await repo.get_by_id(role.id)
        assert fetched is None

    @pytest.mark.asyncio
    async def test_duplicate_role_name_raises(self, db_session):
        repo = RoleRepository(db_session)
        await repo.create(name="Unique")
        with pytest.raises(Exception):
            await repo.create(name="Unique")
            await db_session.flush()


class TestEmployeeRoleAssignment:

    @pytest.mark.asyncio
    async def test_assign_roles_via_employee(self, db_session):
        role_repo = RoleRepository(db_session)
        emp_repo = EmployeeRepository(db_session)

        role1 = await role_repo.create(name="Студент")
        role2 = await role_repo.create(name="Магистр")

        emp = await emp_repo.create(
            max_user_id=1001,
            full_name="Иванов Иван Иванович",
            surname="Иванов",
            first_name="Иван",
            patronymic="Иванович",
        )

        await emp_repo.sync_roles(emp, [role1, role2])
        await db_session.commit()

        fetched = await emp_repo.get_by_id(emp.id)
        assert fetched is not None
        assert len(fetched.roles) == 2
        role_names = {r.name for r in fetched.roles}
        assert role_names == {"Студент", "Магистр"}

    @pytest.mark.asyncio
    async def test_reassign_roles(self, db_session):
        role_repo = RoleRepository(db_session)
        emp_repo = EmployeeRepository(db_session)

        role1 = await role_repo.create(name="A")
        role2 = await role_repo.create(name="B")
        role3 = await role_repo.create(name="C")

        emp = await emp_repo.create(
            max_user_id=1002,
            full_name="Петров Петр Петрович",
        )
        set_committed_value(emp, "roles", [role1, role2])
        await db_session.flush()

        await db_session.execute(
            employee_roles.delete().where(employee_roles.c.employee_id == emp.id)
        )
        await db_session.execute(
            employee_roles.insert().values(employee_id=emp.id, role_id=role3.id)
        )
        await db_session.flush()
        await db_session.commit()

        fetched = await emp_repo.get_by_id(emp.id)
        assert fetched is not None
        assert len(fetched.roles) == 1
        assert fetched.roles[0].name == "C"

    @pytest.mark.asyncio
    async def test_remove_all_roles(self, db_session):
        emp_repo = EmployeeRepository(db_session)

        emp = await emp_repo.create(
            max_user_id=1003,
            full_name="Сидоров Сидор Сидорович",
        )
        await db_session.flush()
        await db_session.commit()

        fetched = await emp_repo.get_by_id(emp.id)
        assert fetched is not None
        assert fetched.roles == []

    @pytest.mark.asyncio
    async def test_list_by_role(self, db_session):
        role_repo = RoleRepository(db_session)
        emp_repo = EmployeeRepository(db_session)

        role = await role_repo.create(name="Студент")

        emp1 = await emp_repo.create(max_user_id=2001, full_name="User A")
        emp2 = await emp_repo.create(max_user_id=2002, full_name="User B")
        emp3 = await emp_repo.create(max_user_id=2003, full_name="User C")

        for emp_obj in [emp1, emp2]:
            await db_session.execute(
                employee_roles.insert().values(employee_id=emp_obj.id, role_id=role.id)
            )
        await db_session.commit()

        by_role = await emp_repo.list_by_role(role.id)
        ids = {e.id for e in by_role}
        assert emp1.id in ids
        assert emp2.id in ids
        assert emp3.id not in ids

    @pytest.mark.asyncio
    async def test_count_by_role(self, db_session):
        role_repo = RoleRepository(db_session)
        emp_repo = EmployeeRepository(db_session)

        role = await role_repo.create(name="Магистр")
        emp1 = await emp_repo.create(max_user_id=3001, full_name="U1")
        emp2 = await emp_repo.create(max_user_id=3002, full_name="U2")

        for emp_obj in [emp1, emp2]:
            await db_session.execute(
                employee_roles.insert().values(employee_id=emp_obj.id, role_id=role.id)
            )
        await db_session.commit()

        count = await emp_repo.count_by_role(role.id)
        assert count == 2
