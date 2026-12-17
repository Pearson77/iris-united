"""Independent, durable email channel. No messenger IDs or SMTP in its queue."""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update

from src.db.models import Conversation, EmailDelivery, EmailDispatch
from src.services.email_transport import normalize_address
from src.services.template_engine import TemplateEngine
from src.services.channel_content import email_content
from src.services.email_quota import quota_summary

def has_email_actor(actor_id):
    """Identity guard only; users-service checks current rights and audience.

    A positive actor is required in every queue snapshot. It is never sufficient
    to send: email resolvers validate the active account and broadcast scope.
    """
    return type(actor_id) is int and actor_id > 0

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
PERSON_TYPES = {"person", "role", "department", "direction", "study_group", "course", "all_employees", "all_students"}


class LeaseLostError(RuntimeError):
    pass


async def cancel_pending(db, broadcast_id, reason):
    ids = select(EmailDispatch.id).where(EmailDispatch.broadcast_id == broadcast_id)
    await db.execute(update(EmailDelivery).where(
        EmailDelivery.dispatch_id.in_(ids), EmailDelivery.status.in_({"pending", "retrying", "preparing"})
    ).values(status="cancelled", error=reason, lease_until=None))
    await db.execute(update(EmailDispatch).where(
        EmailDispatch.broadcast_id == broadcast_id,
        EmailDispatch.status.in_({"pending", "retrying", "planning", "ready"})
    ).values(status="cancelled", error=reason, lease_until=None))


async def already_dispatched(db, broadcast_id):
    return bool(await db.scalar(select(EmailDispatch.id).where(
        EmailDispatch.dispatch_key == f"broadcast:{broadcast_id}"
    )))


async def capture_dispatch(service, broadcast, *, test_profile_id: int | None = None):
    """Called under broadcast lock before its empty messenger-plan shortcut.

    Freeze text/targets/buttons and bounded attachment bytes in the same DB
    transaction as the dispatch. Retrying messengers reuses the existing job.
    """
    if not broadcast.email_enabled:
        return None
    db = service.broadcast_repo.session
    key = f"broadcast:{broadcast.id}" if test_profile_id is None else f"test:{uuid.uuid4().hex}"
    existing = await db.scalar(select(EmailDispatch).where(EmailDispatch.dispatch_key == key))
    if existing:
        return existing
    targets = [{"type": t.target_type, "id": t.target_id,
                "variables": dict(t.recipient_variables or {}), "row": t.source_row_number}
               for t in broadcast.targets]
    if test_profile_id is not None:
        targets = [{"type": "person", "id": test_profile_id, "variables": {}, "row": None}]
    chat_ids = [t["id"] for t in targets if t["type"] == "conversation"]
    chats = list(await db.scalars(select(Conversation).where(Conversation.id.in_(chat_ids)))) if chat_ids else []
    groups = {c.id: c.study_group_id for c in chats}
    for target in targets:
        if target["type"] == "conversation":
            target["group_id"] = groups.get(target["id"])
    snapshot = {
        "title": broadcast.title, "content": broadcast.content, "targets": targets,
        "buttons": [{"text": b.text, "kind": b.kind, "url": b.url} for b in broadcast.buttons],
        "filename": broadcast.attachment_filename, "content_type": broadcast.attachment_content_type,
        "file_id": broadcast.attachment_file_id, "file_size": broadcast.attachment_size,
        "broadcast_id": broadcast.id,
        # Frozen per job: already queued mail retains its original recipients.
        "group_selection_version": 1,
        "routing_version": 2,
        "test_profile_id": test_profile_id,
        # Direct messages keep per-student email rendering. Chat-only targets
        # retain their existing mailing list; verified aggregate aliases can
        # later optimize identical content without changing these semantics.
        "individual_email_targets": not broadcast.send_to_group_chats,
        "chat_personal_email": bool(broadcast.group_chat_personal_messages),
    }
    job = EmailDispatch(broadcast_id=broadcast.id, dispatch_key=key,
                        actor_id=test_profile_id or broadcast.email_actor_id or 0, snapshot=snapshot)
    if not has_email_actor(job.actor_id):
        job.status, job.error = "failed", "Нет подтверждённого права отправлять с почтового ящика"
    elif snapshot.get("file_id"):
        # Persist attachment bytes with the dispatch. Editing/removing a source
        # file after enqueue must not change a letter deferred to another day.
        try:
            await freeze_attachment(service.files_client, job)
        except ValueError as exc:
            job.status, job.error = "failed", str(exc)
        except Exception:
            job.status, job.error = "failed", "Не удалось сохранить вложение для почты; письмо не будет отправлено без файла"
    db.add(job)
    await db.flush()
    return job


async def freeze_attachment(files, job):
    """Runs only in email worker. Retained immutable file ID survives edits."""
    file_id = job.snapshot.get("file_id")
    if not file_id or job.attachment is not None:
        return
    if (job.snapshot.get("file_size") or 0) > MAX_ATTACHMENT_BYTES:
        raise ValueError("Вложение для почты превышает 10 МиБ; MAX/Telegram продолжают отправку")
    response = await files.open_content(file_id)
    try:
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > MAX_ATTACHMENT_BYTES:
                raise ValueError("Вложение для почты превышает 10 МиБ; MAX/Telegram продолжают отправку")
            data.extend(chunk)
        job.attachment = bytes(data)
    finally:
        await response.aclose()


def audience_items(targets):
    items = []
    for t in targets:
        if t["type"] in PERSON_TYPES:
            items.append({"type": t["type"], "ids": [t["id"]] if t["id"] else []})
    return items


def rendered_content(snapshot, recipient, custom):
    variables = TemplateEngine.variables(
        full_name=recipient.get("full_name", ""), surname=recipient.get("surname", ""),
        first_name=recipient.get("first_name", ""), patronymic=recipient.get("patronymic", ""),
        max_user_id=recipient.get("max_user_id"), enable_max_profile_link=False,
        roles=TemplateEngine.resolve_roles(recipient.get("roles") or []),
        chat_link=recipient.get("study_group_chat_link") or "",
        curator_chat_links=TemplateEngine.resolve_curator_chat_links(recipient.get("curator_chat_links")),
        cloud_folder=recipient.get("personal_folder_url") or "",
        group_curator_context=recipient.get("group_curator_context") or [],
        custom_variables=custom,
    )
    # Messenger-only sections are removed before variable substitution. Buttons
    # belong to messenger interactions and never become email text or links.
    return TemplateEngine.apply_html(email_content(snapshot["content"]), variables)


async def plan_dispatch(db, users, job):
    lease = job.lease_until
    snapshot = job.snapshot
    if snapshot.get("routing_version") == 2:
        from src.services.email_routed_outbox import plan_routed_dispatch
        return await plan_routed_dispatch(db, users, job)
    targets = snapshot["targets"]
    personal_items = audience_items(targets)
    if snapshot.get("chat_personal_email"):
        personal_items.extend({"type": "study_group", "ids": [t["group_id"]]}
                              for t in targets if t["type"] == "conversation" and t.get("group_id"))
    personal = (await users.resolve_email_audience(personal_items, job.actor_id))["recipients"]
    group_rows = {}
    for target in targets:
        if target["type"] != "conversation" or not target.get("group_id"):
            continue
        if snapshot.get("chat_personal_email"):
            continue
        key = (target["group_id"], target["row"])
        previous = group_rows.setdefault(key, target)
        if previous["variables"] != target["variables"]:
            raise ValueError("Разные подстановки у двух чатов одной группы и строки Excel")
    group_ids = sorted({key[0] for key in group_rows})
    groups = (await users.resolve_group_email_audience(group_ids, job.actor_id))["groups"] if group_ids else []
    group_lookup = {int(g["group_id"]): g for g in groups}
    if set(group_lookup) != set(group_ids):
        raise ValueError("Не удалось подтвердить все учебные группы для почты")
    if snapshot.get("group_selection_version") == 1 and not snapshot.get("individual_email_targets"):
        selected_items = [item for item in audience_items(targets)
                          if item["type"] in {"all_students", "study_group", "department", "direction", "course"}]
        if selected_items:
            selected = (await users.resolve_selected_group_email_audience(selected_items, job.actor_id))["groups"]
            for group in selected:
                gid = int(group["group_id"])
                group_lookup[gid] = group
                group_rows.setdefault((gid, None), {"variables": {}, "row": None})
            selected_ids = set()
            for group in selected:
                try:
                    address = normalize_address(group.get("mailing_email") or "")
                except (ValueError, TypeError, AttributeError):
                    continue
                if not group.get("ambiguous") and address.casefold().endswith("-iripnews@mirea.ru"):
                    selected_ids.add(int(group["group_id"]))
            # Lists already contain the students. Keep staff and students
            # without a usable list; do not also send a copy to each member.
            personal = [person for person in personal
                        if person.get("kind") != "student" or person.get("study_group_id") not in selected_ids]
    logical = {}

    def add(recipient, row, custom):
        pid = int(recipient["profile_id"])
        key = f"profile:{pid}:row:{row or 0}"
        content = rendered_content(snapshot, recipient, custom)
        if key in logical and logical[key][2] != content:
            raise ValueError("Пересекающиеся почтовые цели содержат разные подстановки; разделите их")
        logical.setdefault(key, (recipient, row, content))

    for recipient in personal:
        matching = [t for t in targets if t["type"] == "person" and t["id"] == recipient["profile_id"]]
        if not matching and snapshot.get("chat_personal_email"):
            matching = [t for t in targets if t["type"] == "conversation"
                        and t.get("group_id") == recipient.get("study_group_id")]
        for target in matching or [{"row": None, "variables": {}}]:
            add(recipient, target["row"], target["variables"])
    deliveries = []
    for key, (recipient, row, content) in logical.items():
        addresses = {}
        invalid = 0
        ambiguous = {str(a).strip().casefold() for a in recipient.get("ambiguous_emails", [])}
        quarantined = False
        for raw in recipient.get("emails", []):
            try:
                address = normalize_address(raw)
                if address.casefold() in ambiguous:
                    quarantined = True
                    continue
                addresses.setdefault(address.casefold(), address)
            except (ValueError, TypeError, AttributeError):
                invalid += 1
        for address in addresses.values():
            digest = hashlib.sha256(address.casefold().encode()).hexdigest()[:24]
            deliveries.append(EmailDelivery(
                dispatch_id=job.id, recipient_key=f"{key}:{digest}", profile_id=recipient["profile_id"],
                recipient_name=recipient.get("full_name", ""),
                address=address, content=content, message_id=f"<irip-{job.id}-{uuid.uuid4().hex}@mirea.ru>",
            ))
        if not addresses or invalid or quarantined:
            deliveries.append(EmailDelivery(
                dispatch_id=job.id, recipient_key=f"{key}:unavailable", profile_id=recipient["profile_id"],
                recipient_name=recipient.get("full_name", ""),
                address="", content="", message_id=f"<irip-{job.id}-{uuid.uuid4().hex}@mirea.ru>",
                status="failed" if invalid or quarantined else "skipped",
                error="Email связан с несколькими активными карточками" if quarantined else
                      "Некорректный email в карточке" if invalid else "Email в карточке отсутствует",
            ))
    for (gid, row), target in group_rows.items():
        group = group_lookup[gid]
        address, status, error = "", "pending", ""
        raw = group.get("mailing_email") or ""
        if not raw.strip():
            status, error = "skipped", group.get("suppression_reason") or "В карточке учебной группы отсутствует адрес рассылки"
        elif group.get("ambiguous"):
            status, error = "failed", "Один почтовый адрес указан у нескольких учебных групп"
        else:
            try:
                address = normalize_address(raw)
                if not address.casefold().endswith("-iripnews@mirea.ru"):
                    raise ValueError
            except (ValueError, TypeError, AttributeError):
                status, error = "failed", "Некорректный адрес групповой рассылки МИРЭА"
                address = ""
        recipient = {"full_name": group["title"], "study_group_chat_link": group.get("max_chat_link", ""),
                     "group_curator_context": group.get("group_curator_context", [])}
        deliveries.append(EmailDelivery(
            dispatch_id=job.id, recipient_key=f"group:{gid}:row:{row or 0}", group_id=gid,
            recipient_name=group["title"], address=address,
            content=rendered_content(snapshot, recipient, target["variables"]),
            message_id=f"<irip-{job.id}-{uuid.uuid4().hex}@mirea.ru>", status=status, error=error,
        ))
    for target in targets:
        if target["type"] == "conversation" and not target.get("group_id"):
            deliveries.append(EmailDelivery(
                dispatch_id=job.id, recipient_key=f"chat:{target['id']}:row:{target['row'] or 0}:unlinked",
                address="", content="", message_id=f"<irip-{job.id}-{uuid.uuid4().hex}@mirea.ru>",
                status="skipped", error="Чат не привязан к учебной группе; почтовые адресаты неизвестны",
            ))
    if lease is not None:
        await db.refresh(job, with_for_update=True)
        if (job.status != "planning" or job.lease_until is None or
                job.lease_until.replace(tzinfo=UTC) != lease.replace(tzinfo=UTC)):
            raise LeaseLostError("Почтовое задание уже перехвачено другим процессом")
    db.add_all(deliveries)
    job.status, job.error, job.lease_until = "ready", "" if deliveries else "Нет разрешённых получателей после проверки правил рассылки", None
    await db.flush()


async def summary(db, broadcast_id, *, include_recipients=False):
    rows = await db.execute(select(EmailDelivery.status, func.count()).join(
        EmailDispatch, EmailDispatch.id == EmailDelivery.dispatch_id
    ).where(EmailDispatch.broadcast_id == broadcast_id).group_by(EmailDelivery.status))
    jobs = await db.execute(select(EmailDispatch.status, EmailDispatch.error).where(
        EmailDispatch.broadcast_id == broadcast_id))
    errors = await db.execute(select(EmailDelivery.error, func.count()).join(
        EmailDispatch, EmailDispatch.id == EmailDelivery.dispatch_id
    ).where(EmailDispatch.broadcast_id == broadcast_id, EmailDelivery.error != "").group_by(EmailDelivery.error))
    copies = await db.execute(select(EmailDelivery.sent_copy_status, func.count()).join(
        EmailDispatch, EmailDispatch.id == EmailDelivery.dispatch_id
    ).where(EmailDispatch.broadcast_id == broadcast_id, EmailDelivery.status == "smtp_accepted")
      .group_by(EmailDelivery.sent_copy_status))
    copy_errors = await db.execute(select(EmailDelivery.sent_copy_error, func.count()).join(
        EmailDispatch, EmailDispatch.id == EmailDelivery.dispatch_id
    ).where(EmailDispatch.broadcast_id == broadcast_id, EmailDelivery.sent_copy_error != "")
      .group_by(EmailDelivery.sent_copy_error))
    recipients = await db.execute(select(EmailDelivery).join(
        EmailDispatch, EmailDispatch.id == EmailDelivery.dispatch_id
    ).where(EmailDispatch.broadcast_id == broadcast_id).order_by(EmailDelivery.id).limit(1000)) if include_recipients else None
    return {"counts": dict(rows.all()), "quota": await quota_summary(db),
            "dispatches": [{"status": s, "error": e} for s, e in jobs],
            "errors": [{"error": e, "count": n} for e, n in errors],
            "sent_copies": dict(copies.all()), "sent_copy_errors": [{"error": e, "count": n} for e, n in copy_errors],
            "recipients": [{"name": r.recipient_name, "address": r.address, "group_id": r.group_id,
                            "profile_id": r.profile_id, "status": r.status, "error": r.error,
                            "available_at": r.available_at.replace(tzinfo=UTC).isoformat() if r.status in {"pending", "retrying"} and r.available_at else None,
                            "sent_copy_status": r.sent_copy_status if r.status == "smtp_accepted" else None}
                           for r in recipients.scalars()] if recipients is not None else []}
