"""MIME formatting and authenticated MIREA SMTP transport for a separate worker.

No SMTP operations belong in the MAX/Telegram delivery loop.  This module never
logs credentials, and a lost response during submission is not blindly retried.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from email import policy
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate
from html.parser import HTMLParser
from pathlib import Path
import re
import smtplib
import ssl
from zoneinfo import ZoneInfo

import bleach
from src.services.channel_content import email_content

SENDER = "iripnews@mirea.ru"
ALLOWED_TAGS = frozenset({
    "p", "br", "b", "strong", "i", "em", "u", "s", "del", "code", "pre",
    "blockquote", "ul", "ol", "li", "h1", "h2", "h3", "h4", "a", "mark",
})


def normalize_address(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 254 or any(c in value for c in "\r\n\x00"):
        raise ValueError("Некорректный адрес электронной почты")
    try:
        parsed = Address(addr_spec=value)
        if not parsed.username or not parsed.domain or "." not in parsed.domain:
            raise ValueError
        parsed.username.encode("ascii")
        domain = parsed.domain.encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Некорректный адрес электронной почты") from exc
    return f"{parsed.username}@{domain}"


class _PlainText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"br", "p", "div", "blockquote", "pre", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("\n• ")
        if tag == "a":
            self.links.append(dict(attrs).get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.links:
            href = self.links.pop()
            if href:
                self.parts.append(f" ({href})")
        if tag in {"p", "li", "ul", "ol", "blockquote", "pre", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def render_body(content: str) -> tuple[str, str]:
    content = email_content(content)
    # Drop active-element contents before parsing/sanitizing markup. Bleach's
    # HTML5 parser is the security boundary; this substitution only removes
    # unwanted script/style text from the visible message.
    content = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", content, flags=re.I | re.S)
    cleaned = bleach.clean(
        content, tags=ALLOWED_TAGS, attributes={"a": ["href", "title"]},
        protocols={"https", "http", "mailto"}, strip=True, strip_comments=True,
    )
    parser = _PlainText()
    parser.feed(cleaned)
    parser.close()
    plain = re.sub(r"\n{3,}", "\n\n", "".join(parser.parts)).strip()
    # The source editor uses literal newlines as paragraph/line separators.
    body = cleaned.replace("\n", "<br>\n")
    body = body.replace("<mark>", '<mark style="background-color:#fff1a8;color:#111111">')
    html = (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8"></head>'
        '<body style="margin:0;padding:24px;font-family:Arial,sans-serif;'
        'font-size:16px;line-height:1.5;color:#111111;background:#ffffff">'
        + body + "</body></html>"
    )
    return plain, html


def build_message(
    *, recipient: str, subject: str, content: str, message_id: str,
    attachments: list[tuple[str, str, bytes]] | None = None,
    max_message_bytes: int = 15 * 1024 * 1024,
) -> EmailMessage:
    recipient = normalize_address(recipient)
    if any(c in subject for c in "\r\n\x00") or len(subject) > 998:
        raise ValueError("Некорректная тема письма")
    if not re.fullmatch(r"<[A-Za-z0-9._-]+@mirea\.ru>", message_id):
        raise ValueError("Некорректный идентификатор письма")
    message = EmailMessage()
    message["From"] = SENDER
    message["To"] = recipient
    message["Reply-To"] = SENDER
    message["Subject"] = subject or "Сообщение ИРИП"
    message["Message-ID"] = message_id
    message["Date"] = formatdate(localtime=False)
    plain, html = render_body(content)
    message.set_content(plain, charset="utf-8")
    message.add_alternative(html, subtype="html", charset="utf-8")
    for filename, content_type, data in attachments or []:
        if any(c in filename for c in "\r\n\x00"):
            raise ValueError("Некорректное имя вложения")
        mime = content_type.partition(";")[0].strip()
        if "/" not in mime:
            mime = "application/octet-stream"
        maintype, subtype = mime.split("/", 1)
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=Path(filename).name)
    if len(message.as_bytes(policy=policy.SMTP)) > max_message_bytes:
        raise ValueError("Письмо с вложениями превышает допустимый размер")
    return message


@dataclass(frozen=True)
class SmtpConfig:
    password: str = field(repr=False)
    host: str = "smtp.mirea.ru"
    port: int = 25
    timeout: float = 15
    # Mailing-list expansion and attachment scanning can outlast the connection
    # timeout. Allow the submission reply more time without retrying uncertainty.
    # The worker passes a committed reservation date. Recheck AFTER TLS/AUTH,
    # immediately before SMTP submission, because either can cross midnight.
    quota_date: date | None = None
    submission_timeout: float = 120


@dataclass(frozen=True)
class SmtpResult:
    status: str
    error: str = ""
    category: str = ""


def submit_message(config: SmtpConfig, message: EmailMessage) -> SmtpResult:
    """Called only by the isolated email worker, with one envelope recipient."""
    if message.get("From") != SENDER:
        return SmtpResult("failed", "Недопустимый отправитель", "validation")
    recipient = normalize_address(str(message["To"]))
    if not config.password:
        return SmtpResult("failed", "Почтовый секрет не настроен", "configuration")
    if config.host != "smtp.mirea.ru" or config.port != 25:
        return SmtpResult("failed", "Не разрешены параметры SMTP-сервера", "configuration")
    smtp = None
    phase = "connect"
    try:
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        smtp = smtplib.SMTP(config.host, config.port, timeout=config.timeout)
        smtp.ehlo()
        if not smtp.has_extn("starttls"):
            return SmtpResult("failed", "SMTP не предложил обязательный STARTTLS", "tls")
        phase = "tls"
        smtp.starttls(context=ctx)
        smtp.ehlo()
        phase = "auth"
        smtp.login(SENDER, config.password)
        if config.quota_date is not None and datetime.now(UTC).astimezone(ZoneInfo("Europe/Moscow")).date() != config.quota_date:
            return SmtpResult("quota_deferred", "Наступили новые московские сутки; письмо ожидает проверки дневного лимита", "quota_day_changed")
        phase = "submission"
        if getattr(smtp, "sock", None) is not None:
            smtp.sock.settimeout(config.submission_timeout)
        refused = smtp.send_message(message, from_addr=SENDER, to_addrs=[recipient])
        if refused:
            temporary = any(400 <= int(value[0]) < 500 for value in refused.values())
            return SmtpResult("retrying" if temporary else "failed", "SMTP отказал получателю", "recipient")
        # A later QUIT/connection-close failure cannot turn acceptance into retry.
        return SmtpResult("smtp_accepted")
    except smtplib.SMTPAuthenticationError as exc:
        return SmtpResult("retrying" if 400 <= exc.smtp_code < 500 else "failed",
                          "SMTP отклонил авторизацию", "authentication")
    except ssl.SSLError:
        if phase == "submission":
            return SmtpResult("unknown", "Защищённое соединение прервалось при SMTP; автоматический повтор запрещён", "uncertain")
        return SmtpResult("failed", "Не удалось проверить защищённое соединение SMTP", "tls")
    except smtplib.SMTPRecipientsRefused as exc:
        temporary = any(400 <= int(value[0]) < 500 for value in exc.recipients.values())
        return SmtpResult("retrying" if temporary else "failed", "SMTP отклонил адрес получателя", "recipient")
    except smtplib.SMTPResponseException as exc:
        return SmtpResult(
            "retrying" if 400 <= exc.smtp_code < 500 else "failed",
            f"SMTP вернул код {exc.smtp_code}", "smtp_response",
        )
    except (OSError, smtplib.SMTPException) as exc:
        if phase == "submission":
            if isinstance(exc, TimeoutError) or isinstance(exc.__context__, TimeoutError):
                return SmtpResult("unknown", "Истекло время ожидания ответа SMTP; письмо могло быть принято, автоматический повтор запрещён", "submission_timeout")
            return SmtpResult("unknown", "Ответ SMTP потерян; автоматический повтор запрещён", "uncertain")
        return SmtpResult("retrying", "SMTP временно недоступен", phase)
    finally:
        if smtp is not None:
            try:
                smtp.close()
            except (OSError, smtplib.SMTPException):
                pass
