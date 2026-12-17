from __future__ import annotations


class AppError(RuntimeError):
    pass


class NotFoundError(AppError):
    pass


class DuplicateError(AppError):
    pass


class ImportError_(AppError):
    pass
