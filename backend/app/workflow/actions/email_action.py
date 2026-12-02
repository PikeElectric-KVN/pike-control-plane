"""Send email action — uses SendGrid API via httpx.

The SendGrid API key and sender identity (email/name) are looked up per-app
from the `app_integrations` table at run time. Apps that have not configured
their own SendGrid integration cause this action to short-circuit with a
warning — there is no platform-key fallback.
"""
from __future__ import annotations

import base64
import mimetypes
import re
import httpx

from app.core.logger import get_logger
from app.models.app_integration import SENDGRID
from app.services.integration_service import IntegrationService
from app.workflow.actions import ActionError

logger = get_logger(__name__)


from app.workflow.template import render as _render_full

def _render(template: str, record: dict) -> str:
    """Email's original _render only took (template, record). Forward to the
    shared renderer with an empty context to preserve the same call sites."""
    return _render_full(template, record, {})


def _attachment_from_record_field(value: str, fallback_name: str) -> dict | None:
    """Convert a record's file-field value into a SendGrid attachment dict.

    Supports the two shapes the platform stores file values as:
      - data URI:  data:image/png;name=foo.png;base64,iVBOR…
      - data URI:  data:image/png;base64,iVBOR…           (no embedded name)
      - http(s):   https://example.com/path/file.pdf

    Returns None when the value is empty or can't be turned into an attachment.
    """
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None

    # data: URI — decode in-place
    if s.startswith("data:"):
        header_match = re.match(r"data:([^;,]+)?(;[^,]*)?,(.*)", s, re.DOTALL)
        if not header_match:
            return None
        mime = (header_match.group(1) or "application/octet-stream").strip()
        params = header_match.group(2) or ""
        b64 = header_match.group(3) or ""
        if not b64:
            return None
        # Pull filename out of the parameter list if present (name=foo.png;base64)
        name_match = re.search(r"name=([^;]+)", params)
        filename = name_match.group(1).strip() if name_match else fallback_name
        try:
            # SendGrid requires the content to already be base64; data: URIs already are.
            # Strip any whitespace just in case.
            return {
                "content": b64.strip(),
                "filename": filename or fallback_name,
                "type": mime,
                "disposition": "attachment",
            }
        except Exception:
            return None

    # http(s) URL — synchronous fetch is fine here since we're already in an async action;
    # we don't want to add a second event loop. Use httpx async client outside this fn.
    return {"_url": s, "_fallback_name": fallback_name}


async def _resolve_record_attachments(
    record: dict,
    field_names: list[str],
) -> list[dict]:
    """Build attachment dicts from a list of file-typed field names on the record.
    Fetches HTTP(S) URLs lazily, base64-encoding their bytes.
    """
    out: list[dict] = []
    pending_urls: list[tuple[dict, str, str]] = []  # (placeholder, url, fallback_name)
    for fname in field_names:
        raw = record.get(fname)
        if raw is None:
            continue
        att = _attachment_from_record_field(str(raw), fname)
        if not att:
            continue
        if att.get("_url"):
            pending_urls.append((att, att["_url"], att["_fallback_name"]))
        else:
            out.append(att)

    if pending_urls:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            for placeholder, url, fallback_name in pending_urls:
                try:
                    r = await client.get(url)
                    if r.status_code >= 400:
                        continue
                    content_b64 = base64.b64encode(r.content).decode("ascii")
                    # Try the response Content-Type, else guess from URL extension
                    mime = r.headers.get("content-type", "").split(";")[0].strip() \
                        or mimetypes.guess_type(url)[0] \
                        or "application/octet-stream"
                    # Filename from URL path
                    url_name = url.split("/")[-1].split("?")[0] or fallback_name
                    out.append({
                        "content": content_b64,
                        "filename": url_name,
                        "type": mime,
                        "disposition": "attachment",
                    })
                except Exception:
                    continue
    return out


async def send_email(action_config: dict, record: dict, context: dict, db) -> dict:
    """
    action_config keys:
      recipient                 – static email OR {{field_name}} token
      subject                   – static text OR template with {{tokens}}
      body                      – plain-text body with optional {{tokens}}
      attachment_field_names    – list of file-typed column names on the
                                   triggering record. Each non-empty value is
                                   parsed (data URI) or fetched (http URL) and
                                   added as an email attachment.

    context keys (set by a preceding python step):
      attachments               – list of {content: base64str, filename: str}
                                   merged with the field-derived attachments.

    Returns a dict with a `logs` key summarising what was sent.
    """
    log_lines: list[str] = []

    app_id = context.get("_app_id") if context else None
    if not app_id:
        msg = "send_email called without app context — email skipped"
        logger.warning(msg)
        log_lines.append(f"[WARN] {msg}")
        return {"logs": "\n".join(log_lines)}

    integration = await IntegrationService(db).get_integration(app_id, SENDGRID)
    if not integration:
        msg = "No SendGrid integration configured for this app — email skipped"
        logger.warning(msg, app_id=app_id)
        log_lines.append(f"[WARN] {msg}")
        return {"logs": "\n".join(log_lines)}

    sender_email = integration.metadata.get("sender_email")
    sender_name = integration.metadata.get("sender_name")
    if not sender_email or not sender_name:
        msg = "SendGrid integration is missing sender_email/sender_name — email skipped"
        logger.warning(msg, app_id=app_id)
        log_lines.append(f"[WARN] {msg}")
        return {"logs": "\n".join(log_lines)}

    recipient = _render(action_config.get("recipient") or action_config.get("to", ""), record).strip()
    subject = _render(action_config.get("subject", "(no subject)"), record)
    body = _render(action_config.get("body", ""), record)

    if not recipient:
        msg = "recipient is empty after rendering — email skipped"
        logger.warning("send_email: " + msg)
        log_lines.append(f"[WARN] {msg}")
        return {"logs": "\n".join(log_lines)}

    log_lines.append(f"To:      {recipient}")
    log_lines.append(f"Subject: {subject}")

    payload: dict = {
        "personalizations": [{"to": [{"email": recipient}]}],
        "from": {"email": sender_email, "name": sender_name},
        "subject": subject,
        "content": [{"type": "text/plain", "value": body}],
    }

    # Combine context-supplied attachments (from a prior Python step) with any
    # attachments derived from configured record file fields.
    attachments: list[dict] = []
    for a in context.get("attachments", []) or []:
        attachments.append({
            "content": a["content"],
            "filename": a.get("filename", "attachment"),
            "type": a.get("type", "application/octet-stream"),
            "disposition": "attachment",
        })

    # Fallback convention used by AI-generated Python steps: paired keys
    # `<name>_b64` (base64 string) + `<name>_filename` get auto-attached.
    # An optional `<name>_mime` overrides the guessed content-type.
    paired_b64 = {
        k[:-4]: v for k, v in context.items()
        if k.endswith("_b64") and isinstance(v, str) and v
    }
    for stem, b64 in paired_b64.items():
        fname = context.get(f"{stem}_filename")
        if not isinstance(fname, str) or not fname:
            continue
        mime = context.get(f"{stem}_mime")
        if not isinstance(mime, str) or not mime:
            mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
        attachments.append({
            "content": b64,
            "filename": fname,
            "type": mime,
            "disposition": "attachment",
        })
        log_lines.append(f"Attached from context: {fname} ({mime})")

    field_names = action_config.get("attachment_field_names") or []
    if isinstance(field_names, list) and field_names:
        try:
            field_atts = await _resolve_record_attachments(record, [str(n) for n in field_names])
            attachments.extend(field_atts)
            log_lines.append(
                f"Resolved {len(field_atts)} attachment(s) from record fields: {', '.join(field_names)}"
            )
        except Exception as exc:
            log_lines.append(f"[WARN] Failed to resolve record attachments: {exc}")

    if attachments:
        payload["attachments"] = attachments
        log_lines.append(
            f"Attachments: {len(attachments)} file(s): "
            + ", ".join(a.get("filename", "?") for a in attachments)
        )

    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={
                "Authorization": f"Bearer {integration.key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )

    if response.status_code >= 400:
        err_msg = f"SendGrid API error {response.status_code}: {response.text[:200]}"
        logger.error("send_email: " + err_msg)
        log_lines.append(f"[ERROR] {err_msg}")
        raise ActionError(err_msg, logs="\n".join(log_lines))
    else:
        log_lines.append(f"[OK] Email delivered (HTTP {response.status_code})")
        logger.info(
            "send_email: sent",
            recipient=recipient,
            subject=subject,
            attachments=len(attachments),
        )

    return {"logs": "\n".join(log_lines)}
