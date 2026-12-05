from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from ingest.messages.read import read


ROOT = Path(__file__).resolve().parents[2]
PACK = Path(os.environ.get("KK_PACK", ROOT / "data" / "pack"))
pytestmark = pytest.mark.skipif(
    not (PACK / "schema").exists(),
    reason="pack not in data/pack (set KK_PACK)",
)

CHAT = (
    PACK
    / "this-week"
    / "larkhall"
    / "whatsapp"
    / "WhatsApp Chat - Maya Fernandes"
    / "_chat.txt"
)
CHAT_LINE = re.compile(r"^\[(\d{2}/\d{2}/\d{4}), (\d{2}:\d{2}:\d{2})\]")


def test_all_emails_are_read_and_message_ids_are_unique():
    messages = read(PACK)["messages"]
    email_messages = [message for message in messages if message["channel"] == "email"]
    email_files = set((PACK / "clients/larkhall/email").glob("*.eml"))
    email_files.update((PACK / "this-week/larkhall/email").glob("*.eml"))

    assert len(email_messages) == len(email_files)
    assert {PACK / message["source"]["file"] for message in email_messages} == email_files
    assert len({message["id"] for message in messages}) == len(messages)


def test_whatsapp_total_and_voice_note_transcript_come_from_pack():
    messages = read(PACK)["messages"]
    whatsapp_messages = [message for message in messages if message["channel"] != "email"]
    timestamps = set()
    for line in CHAT.read_text(encoding="utf-8").splitlines():
        match = CHAT_LINE.match(line.replace("\u200e", ""))
        if match:
            timestamps.add(match.groups())

    assert len(whatsapp_messages) == len(timestamps)
    voice_note = next(message for message in whatsapp_messages if message["channel"] == "voice_note")
    transcript = PACK / voice_note["transcript_file"]
    assert voice_note["body"] == transcript.read_text(encoding="utf-8").strip()
    assert voice_note["attachments"] == ["00000008-AUDIO-2026-12-02-07-41-00.opus"]


def test_bluebell_sender_is_preserved_exactly_as_written():
    messages = read(PACK)["messages"]
    bank_update = next(
        message
        for message in messages
        if message["source"]["file"].endswith("2026-11-20_1018_bluebell_bank_update.eml")
    )

    assert bank_update["sender"] == "Bluebell Coffee Imports Accounts <accounts@bluebell-coffee.test>"
