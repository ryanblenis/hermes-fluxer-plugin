"""The typing indicator must die with its turn, on every lane that arms it.

Hermes core refreshes typing with ``send_typing`` from several places -- the
turn's keep-alive (every ~2s), a progress bubble restoring its indicator after
an edit, a queued follow-up re-arming for its own message -- while
``stop_typing`` is only guaranteed for the keep-alive, keyed on the turn that
armed it. A loop keyed per turn therefore survived any arm whose matching stop
never arrived (a different container, a different anchor, a lane that has no
stop at all) and refreshed that channel forever: the user saw "Hermes is
typing" in every channel they had talked to, long after the answers landed.

These tests pin the lifecycle that makes that impossible: one loop per chat,
every ``send_typing`` a keep-alive beat, and a loop that retires itself when the
beats stop.
"""

from __future__ import annotations

import asyncio

import pytest

import adapter as fluxer_adapter
from gateway.config import PlatformConfig

CHAT = "chan-typing"
ANOTHER_TURN = "msg-another-turn"


def _adapter(**extra) -> fluxer_adapter.FluxerAdapter:
    options = {
        "bot_token": "app.secret",
        "allow_all_users": True,
        "require_mention": False,
        "thread_replies": False,
        "delivery_verification": False,
    }
    options.update(extra)
    return fluxer_adapter.FluxerAdapter(PlatformConfig(enabled=True, extra=options))


def _recorder(adapter) -> list[str]:
    calls: list[str] = []

    async def fake_request(method, path, **kwargs):
        calls.append(path)
        return {}

    adapter._request = fake_request
    return calls


def _fast_typing(monkeypatch, *, refresh=0.01, stale=0.05) -> None:
    monkeypatch.setattr(fluxer_adapter, "_TYPING_REFRESH_SECONDS", refresh)
    monkeypatch.setattr(fluxer_adapter, "_TYPING_STALE_SECONDS", stale)


@pytest.mark.asyncio
async def test_an_arm_with_no_matching_stop_retires_itself(monkeypatch):
    """The leak: a lane arms typing, no stop for that key ever arrives."""
    _fast_typing(monkeypatch)
    adapter = _adapter()
    calls = _recorder(adapter)

    await adapter.send_typing(CHAT, metadata={"reply_to_message_id": ANOTHER_TURN})
    for _ in range(20):
        await asyncio.sleep(0.01)
    assert calls, "the indicator never refreshed at all"
    seen = len(calls)
    # No keep-alive beats arrive: the loop must stop instead of refreshing forever.
    for _ in range(30):
        await asyncio.sleep(0.01)
    assert len(calls) == seen, "typing kept refreshing after its turn stopped beating"
    assert adapter._typing_tasks == {}
    assert adapter._typing_beats == {}


@pytest.mark.asyncio
async def test_a_keep_alive_beat_holds_the_indicator_up(monkeypatch):
    """A running turn beats every ~2s; the loop must not retire under it."""
    _fast_typing(monkeypatch, refresh=0.01, stale=0.06)
    adapter = _adapter()
    calls = _recorder(adapter)

    await adapter.send_typing(CHAT)
    for _ in range(25):
        await adapter.send_typing(CHAT)  # the keep-alive's idempotent refresh
        await asyncio.sleep(0.01)
    assert len(calls) >= 3, "a live turn lost its indicator to the staleness window"
    assert CHAT in adapter._typing_tasks

    await adapter.stop_typing(CHAT)
    assert adapter._typing_tasks == {}


@pytest.mark.asyncio
async def test_a_stop_clears_the_loop_even_from_another_turn_anchor(monkeypatch):
    """Arm on one turn's metadata, stop with another's (or none): same chat, same indicator."""
    _fast_typing(monkeypatch, refresh=5.0, stale=60.0)
    adapter = _adapter()
    _recorder(adapter)

    await adapter.send_typing(CHAT, metadata={"reply_to_message_id": ANOTHER_TURN})
    other = asyncio.create_task(adapter.stop_typing(CHAT))
    await asyncio.wait_for(other, timeout=2)

    assert adapter._typing_tasks == {}, "a mismatched turn key orphaned the typing loop"
    assert adapter._typing_beats == {}


@pytest.mark.asyncio
async def test_a_paused_chat_retires_the_loop_before_the_next_refresh(monkeypatch):
    """The final delivery/approval pause means nothing should be typing."""
    _fast_typing(monkeypatch, refresh=0.01, stale=60.0)
    adapter = _adapter()
    calls = _recorder(adapter)

    await adapter.send_typing(CHAT)
    for _ in range(10):
        await asyncio.sleep(0.01)
    paused = getattr(adapter, "_typing_paused", None)
    if paused is None:
        paused = set()
        adapter._typing_paused = paused
    paused.add(CHAT)
    seen = len(calls)
    for _ in range(20):
        await asyncio.sleep(0.01)
    assert len(calls) == seen, "a paused chat kept showing a typing indicator"
    assert adapter._typing_tasks == {}


@pytest.mark.asyncio
async def test_one_loop_per_chat_not_one_per_turn(monkeypatch):
    """Several turns of the same chat share the indicator; none leaves a second loop."""
    _fast_typing(monkeypatch, refresh=5.0, stale=60.0)
    adapter = _adapter()
    _recorder(adapter)

    await adapter.send_typing(CHAT, metadata={"reply_to_message_id": "msg-a"})
    await adapter.send_typing(CHAT, metadata={"reply_to_message_id": "msg-b"})
    assert len(adapter._typing_tasks) == 1

    # One turn finishing must not orphan the other lane's indicator; the next
    # keep-alive re-arms it within the interval anyway.
    await adapter.stop_typing(CHAT, metadata={"reply_to_message_id": "msg-a"})
    await adapter.send_typing(CHAT, metadata={"reply_to_message_id": "msg-b"})
    await adapter.stop_typing(CHAT)
    assert adapter._typing_tasks == {}
