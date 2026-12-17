from __future__ import annotations

import logging

from src.repositories.employee_repository import EmployeeRepository
from src.repositories.role_repository import RoleRepository

logger = logging.getLogger(__name__)


class EmployeeService:
    def __init__(
        self, employee_repo: EmployeeRepository, role_repo: RoleRepository
    ) -> None:
        self.employee_repo = employee_repo
        self.role_repo = role_repo
