"""Event-news-only 42MB adaptation of reviewed Sent archive.

Copy accepted SMTP MIME to the existing special-use Sent folder over TLS.

This module has no SMTP operation. A retry searches Message-ID before APPEND,
including recovery after a lost APPEND response. No folders are created and no
messages are removed or marked as read outside this new copy.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from email import policy
from email.parser import BytesParser
import imaplib
import re
import ssl

from src.services.email_transport import SENDER, SmtpConfig


@dataclass(frozen=True)
class ArchiveResult:
    status: str
    error: str = ""
    folder: str = ""


def _sent_folder(rows) -> str:
    folders = set()
    for raw in rows or []:
        if not isinstance(raw, bytes):
            continue
        match = re.fullmatch(rb'\(([^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (.+)', raw)
        if match and b'\\sent' in match[1].lower().split():
            folder = match[2].decode("ascii")
            if any(c in folder for c in "\r\n\x00") or len(folder) > 512:
                raise ValueError
            folders.add(folder)
    if len(folders) != 1:
        raise ValueError("Не удалось однозначно найти папку «Отправленные»")
    return folders.pop()


def archive_message(config: SmtpConfig, message_id: str, mime: bytes, accepted_at: datetime) -> ArchiveResult:
    if (not config.password or not mime or len(mime) > 42_000_000 or
            not re.fullmatch(r"<[A-Za-z0-9._-]+@mirea\.ru>", message_id)):
        return ArchiveResult("failed", "Некорректные данные копии письма")
    parsed = BytesParser(policy=policy.default).parsebytes(mime, headersonly=True)
    if parsed.get("Message-ID") != message_id or parsed.get("From") != SENDER:
        return ArchiveResult("failed", "Копия письма не соответствует отправке")
    client = None
    try:
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        client = imaplib.IMAP4_SSL("imap.mirea.ru", 993, ssl_context=context, timeout=config.timeout)
        client.login(SENDER, config.password)
        status, folders = client.list()
        if status != "OK":
            return ArchiveResult("retrying", "Не удалось получить папки почтового ящика")
        try:
            folder = _sent_folder(folders)
        except (ValueError, UnicodeError):
            return ArchiveResult("failed", "Не удалось однозначно найти папку «Отправленные»")
        status, _ = client.select(folder, readonly=True)
        if status != "OK":
            return ArchiveResult("retrying", "Папка «Отправленные» временно недоступна")
        status, found = client.uid("SEARCH", None, "HEADER", "Message-ID", '"' + message_id + '"')
        if status != "OK" or not isinstance(found, list) or not found or not isinstance(found[0], bytes):
            return ArchiveResult("retrying", "Не удалось проверить наличие копии письма")
        if found[0].strip():
            return ArchiveResult("saved", folder=folder)
        status, _ = client.append(folder, r"\Seen", imaplib.Time2Internaldate(accepted_at), mime)
        if status != "OK":
            return ArchiveResult("retrying", "Не удалось сохранить копию в «Отправленные»")
        return ArchiveResult("saved", folder=folder)
    except (imaplib.IMAP4.error, OSError, TimeoutError, ValueError):
        # Never include server diagnostic text: it can expose mailbox data or
        # authentication responses. A lost APPEND response is deduped next time.
        return ArchiveResult("retrying", "Копия письма ожидает соединения с IMAP МИРЭА")
    finally:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass
