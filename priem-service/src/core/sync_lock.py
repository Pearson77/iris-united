from __future__ import annotations


class AuthGuard:

    _running_sources: set[str] = set()

    @classmethod
    def acquire(cls, source_id: str) -> bool:
        if source_id in cls._running_sources:
            return False
        cls._running_sources.add(source_id)
        return True

    @classmethod
    def release(cls, source_id: str) -> None:
        cls._running_sources.discard(source_id)

    @classmethod
    def get_running(cls) -> set[str]:
        return set(cls._running_sources)
