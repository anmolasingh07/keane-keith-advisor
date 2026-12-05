from __future__ import annotations

import email.policy
import email.utils
import re
from collections import OrderedDict
from datetime import datetime
from email.parser import BytesParser
from pathlib import Path


_CHAT_LINE = re.compile(r"^\[(\d{2}/\d{2}/\d{4}), (\d{2}:\d{2}:\d{2})\] ([^:]+): (.*)$")
_ATTACHMENT = re.compile(r"<attached: ([^>]+)>")
_ENCRYPTION_NOTICE = "Messages and calls are end-to-end encrypted."


def _email_body_and_attachments(message):
    body = None
    attachments = []
    for part in message.walk():
        filename = part.get_filename()
        if filename:
            attachments.append(str(filename))
        if part.get_content_disposition() == "attachment":
            continue
        if body is None and part.get_content_type() == "text/plain":
            body = part.get_content()
    return (body or "").strip(), attachments


def _read_emails(pack: Path, client: str) -> list[dict]:
    email_dir = pack / "clients" / client / "email"
    this_week_dir = pack / "this-week" / client / "email"
    files = sorted(email_dir.glob("*.eml")) + sorted(this_week_dir.glob("*.eml"))
    messages = []
    for path in files:
        message = BytesParser(policy=email.policy.default).parsebytes(path.read_bytes())
        message_date = email.utils.parsedate_to_datetime(str(message["Date"]))
        message_id = str(message["Message-ID"]).strip().strip("<>")
        body, attachments = _email_body_and_attachments(message)
        recipients = [
            address
            for _, address in email.utils.getaddresses(
                [str(value) for header in ("To", "Cc") for value in message.get_all(header, [])]
            )
            if address
        ]
        relative_path = path.relative_to(pack).as_posix()
        messages.append(
            {
                "id": f"lar-msg-email-{message_date:%Y%m%d-%H%M}",
                "client": client,
                "channel": "email",
                "source": {"file": relative_path, "message_id": message_id},
                "timestamp": message_date.isoformat(),
                "sender": str(message["From"]),
                "recipients": recipients,
                "subject": str(message["Subject"]),
                "body": body,
                "attachments": attachments,
                "transcript_file": None,
            }
        )
    return messages


def _chat_events(path: Path):
    events = []
    current = None
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.replace("\u200e", "")
        match = _CHAT_LINE.match(line)
        if match:
            if match.group(4).startswith(_ENCRYPTION_NOTICE):
                continue
            if current is not None:
                events.append(current)
            date_text, time_text, sender, body = match.groups()
            timestamp = datetime.strptime(
                f"{date_text} {time_text}", "%d/%m/%Y %H:%M:%S"
            )
            current = {
                "timestamp": timestamp,
                "sender": sender,
                "line": line_number,
                "body_lines": [],
                "attachments": [],
            }
            current["body_lines"].append(body)
        elif current is not None:
            current["body_lines"].append(line)
    if current is not None:
        events.append(current)

    grouped = OrderedDict()
    for event in events:
        timestamp = event["timestamp"]
        group = grouped.setdefault(
            timestamp,
            {
                "timestamp": timestamp,
                "sender": event["sender"],
                "line": event["line"],
                "body_lines": [],
                "attachments": [],
            },
        )
        for body_line in event["body_lines"]:
            attachment_names = _ATTACHMENT.findall(body_line)
            group["attachments"].extend(attachment_names)
            remainder = _ATTACHMENT.sub("", body_line).strip()
            if remainder:
                group["body_lines"].append(remainder)
    return list(grouped.values())


def _read_whatsapp(pack: Path, client: str) -> list[dict]:
    chat_path = (
        pack
        / "this-week"
        / client
        / "whatsapp"
        / "WhatsApp Chat - Maya Fernandes"
        / "_chat.txt"
    )
    relative_chat_path = chat_path.relative_to(pack).as_posix()
    messages = []
    for event in _chat_events(chat_path):
        timestamp = event["timestamp"]
        attachments = event["attachments"]
        transcript_file = None
        voice_notes = [name for name in attachments if name.lower().endswith(".opus")]
        if voice_notes:
            transcript_file = (
                f"this-week/{client}/transcripts/{Path(voice_notes[0]).stem}.txt"
            )
            body = (pack / transcript_file).read_text(encoding="utf-8").strip()
            channel = "voice_note"
        else:
            body = "\n".join(event["body_lines"]).strip()
            channel = "whatsapp"
        messages.append(
            {
                "id": f"lar-msg-wa-{timestamp:%Y%m%d-%H%M%S}",
                "client": client,
                "channel": channel,
                "source": {"file": relative_chat_path, "line": event["line"]},
                "timestamp": timestamp.isoformat(),
                "sender": event["sender"],
                "subject": None,
                "body": body,
                "attachments": attachments,
                "transcript_file": transcript_file,
            }
        )
    return messages


def read(pack: Path, client: str = "larkhall") -> dict:
    pack = Path(pack)
    return {"messages": _read_emails(pack, client) + _read_whatsapp(pack, client)}
