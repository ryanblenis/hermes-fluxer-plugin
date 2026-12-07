"""Platform notices arrive as MESSAGE_CREATE and must never start a turn.

The live failure this pins down: opening a thread off a message in a channel
posts a ``type: 18`` THREAD_CREATED notice into that channel, with the new
thread's name as ``content`` and the human who created the thread as
``author``. Nothing else in the payload marks it as a notice, so the adapter
answered it in the channel — an unprompted reply about a word the person never
typed. The same reply then anchored on the notice, and Fluxer refuses to reply
to a system message, which is what surfaced host-side as a redelivered
"Recovered reply".
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

import adapter as fluxer_adapter
from gateway.config import PlatformConfig


def _adapter() -> fluxer_adapter.FluxerAdapter:
    adapter = fluxer_adapter.FluxerAdapter(
        PlatformConfig(
            enabled=True,
            extra={
                "bot_token": "app.secret",
                "allow_all_users": True,
                "require_mention": False,
                "delivery_verification": False,
            },
        )
    )
    adapter.bot_user_id = "bot-1"
    return adapter


@pytest.mark.asyncio
async def test_a_thread_created_notice_never_starts_a_turn():
    adapter = _adapter()
    adapter.handle_message = AsyncMock()

    await adapter._handle_message_create(
        {
            "id": "notice-1",
            "channel_id": "chan-1",
            "content": "testing",
            "type": 18,
            "author": {"id": "owner-user", "username": "Gwyn", "bot": False},
        },
        {"op": 0, "t": "MESSAGE_CREATE", "d": {}},
    )

    adapter.handle_message.assert_not_awaited()


def test_only_ordinary_messages_and_replies_are_answerable():
    notice = {"type": 18, "content": "testing"}

    assert fluxer_adapter._is_platform_system_message(notice) is True
    assert fluxer_adapter._is_platform_system_message({"type": 7}) is True  # member join
    assert fluxer_adapter._is_platform_system_message({"type": "18"}) is True
    assert fluxer_adapter._is_platform_system_message({"type": 0}) is False
    assert fluxer_adapter._is_platform_system_message({"type": 19}) is False  # reply
    assert fluxer_adapter._is_platform_system_message({"type": "default"}) is False
    # Payloads that carry no type at all are ordinary messages (older events).
    assert fluxer_adapter._is_platform_system_message({"content": "hi"}) is False
