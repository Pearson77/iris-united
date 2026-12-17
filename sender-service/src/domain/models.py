from __future__ import annotations

from pydantic import BaseModel, Field


class RoleDTO(BaseModel):
    id: int
    name: str


class EmployeeDTO(BaseModel):
    id: int
    max_user_id: int
    full_name: str
    surname: str = ""
    first_name: str = ""
    patronymic: str = ""
    roles: list[RoleDTO] = Field(default_factory=list)


class BroadcastDTO(BaseModel):
    id: int
    title: str = ""
    content: str
    status: str
