"""Разовый перенос служебных записок и распоряжений из S3 в облако.

До 2026-09-28 все документы мероприятий лежали в нашем S3, и ссылка на СЗ в
выгрузке вела на портал. Теперь СЗ и распоряжения живут в общих папках
дирекции на cloud.mirea.ru; этот перенос догоняет туда загруженные раньше.

Запуск внутри контейнера events-service:

    python -m src.services.official_documents_move            # что будет перенесено
    python -m src.services.official_documents_move --apply    # перенести

Прежний файл в S3 по умолчанию остаётся: перенос нельзя откатить, если его
удалить, а место он почти не занимает. `--delete-old` убирает и его.

Каждый документ фиксируется отдельной транзакцией: оборвавшийся на середине
прогон запускается заново и подхватывает то, что не успел.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import Settings, get_settings
from src.db.models import DOC_MEMO, DOC_ORDER, Event, EventDocument
from src.services.cloud_folder import official_document_target
from src.services.files_client import (
    CATEGORY_EVENT_OFFICIAL,
    FilesClient,
    FilesServiceError,
)

logger = logging.getLogger(__name__)


class MoveAborted(RuntimeError):
    """Облако не выдало ссылку: files-service кладёт `event_official` в S3.

    Продолжать бессмысленно — каждый следующий документ просто лёг бы вторым
    экземпляром в тот же S3.
    """


@dataclass(slots=True)
class MoveResult:
    document_id: int
    event_id: int
    kind: str
    file_name: str
    cloud_url: str = ""
    error: str = ""


async def pending_documents(session: AsyncSession) -> list[EventDocument]:
    result = await session.execute(
        select(EventDocument)
        .where(
            EventDocument.kind.in_((DOC_MEMO, DOC_ORDER)),
            EventDocument.cloud_url == "",
            EventDocument.file_id.is_not(None),
        )
        .order_by(EventDocument.id)
    )
    return list(result.scalars())


async def _read(files_client, file_id: int) -> bytes:
    response = await files_client.open_content(file_id)
    try:
        return b"".join([chunk async for chunk in response.aiter_bytes()])
    finally:
        await response.aclose()


async def move_document(
    session: AsyncSession,
    document: EventDocument,
    files_client,
    settings: Settings,
    *,
    delete_old: bool = False,
) -> MoveResult:
    event = await session.get(Event, document.event_id)
    result = MoveResult(
        document_id=document.id,
        event_id=document.event_id,
        kind=document.kind,
        file_name=document.file_name,
    )
    target = official_document_target(
        event, document.kind, document.file_name, settings
    ) if event is not None else None
    if target is None:
        result.error = "перенос выключен или мероприятие не найдено"
        return result
    folder, filename = target

    old_file_id = document.file_id
    try:
        content = await _read(files_client, old_file_id)
        uploaded = await files_client.upload(
            folder=folder,
            filename=filename,
            content=content,
            content_type=document.content_type or "application/octet-stream",
            owner_profile_id=document.uploaded_by_profile_id,
            category=CATEGORY_EVENT_OFFICIAL,
        )
    except FilesServiceError as exc:
        result.error = str(exc)
        return result

    link = str(uploaded.get("external_url") or "")
    if not link:
        await files_client.delete(uploaded.get("id"))
        raise MoveAborted(
            "files-service сохранил файл не в облако: проверьте "
            "FILES_NEXTCLOUD_CATEGORIES=event_official и NEXTCLOUD_SHARE_TOKEN"
        )

    document.file_id = uploaded.get("id")
    document.cloud_url = link
    document.file_name = str(uploaded.get("original_filename") or filename)
    await session.commit()
    result.cloud_url = link
    result.file_name = document.file_name

    if delete_old:
        await files_client.delete(old_file_id)
    return result


async def run(
    session: AsyncSession,
    files_client,
    settings: Settings,
    *,
    apply: bool,
    delete_old: bool = False,
) -> list[MoveResult]:
    documents = await pending_documents(session)
    if not apply:
        return [
            MoveResult(
                document_id=document.id,
                event_id=document.event_id,
                kind=document.kind,
                file_name=document.file_name,
            )
            for document in documents
        ]
    results: list[MoveResult] = []
    for document in documents:
        results.append(
            await move_document(
                session, document, files_client, settings, delete_old=delete_old
            )
        )
    return results


async def _main(apply: bool, delete_old: bool) -> int:
    from src.core.database import Database

    settings = get_settings()
    database = Database(settings.database_url)
    files_client = FilesClient.from_settings(settings)
    try:
        async with database.session() as session:
            try:
                results = await run(
                    session, files_client, settings, apply=apply, delete_old=delete_old
                )
            except MoveAborted as exc:
                print(f"ОСТАНОВЛЕНО: {exc}")
                return 2
    finally:
        await files_client.close()
        await database.dispose()

    failed = 0
    for item in results:
        status = "ошибка: " + item.error if item.error else (item.cloud_url or "будет перенесён")
        failed += bool(item.error)
        print(f"#{item.document_id} мероприятие {item.event_id} [{item.kind}] {item.file_name} -> {status}")
    verb = "перенесено" if apply else "к переносу"
    print(f"Итого {verb}: {len(results) - failed}, ошибок: {failed}")
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="перенести, а не только показать")
    parser.add_argument(
        "--delete-old", action="store_true", help="удалить прежний файл из S3"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    raise SystemExit(asyncio.run(_main(args.apply, args.delete_old)))


if __name__ == "__main__":
    main()
