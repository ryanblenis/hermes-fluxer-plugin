"""The approval wait must look alive, and a prompt that expired must stop acting live.

Three failures this pins down, all seen in a real Fluxer session:

* the typing indicator retired ~12s after the approval prompt went out, because
  the agent lane is blocked inside the wait and no keep-alive beat can arrive --
  so the chat showed nothing for the remaining four minutes;
* a timed-out prompt stayed tappable, and a later tap rewrote it to
  "Resolved: approved once" even though core had returned a denial to the tool;
* nothing removed the prompt's buttons, so it kept inviting a decision that
  could no longer be made.
"""

from __future__ import annotations

import asyncio
import sys
import types

import pytest

import adapter as fluxer_adapter
from gateway.config import PlatformConfig

CHAT = "chan-approval"
SESSION = "agent:main:fluxer:channel:chan-approval:user-1"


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


def _typing_recorder(adapter) -> list[str]:
    calls: list[str] = []

    async def fake_request(method, path, **kwargs):
        calls.append(path)
        return {}

    adapter._request = fake_request
    return calls


def _edit_recorder(adapter) -> list[tuple]:
    edits: list[tuple] = []

    async def fake_edit(chat_id, message_id, content, **kwargs):
        edits.append((chat_id, message_id, content))
        return fluxer_adapter.SendResult(success=True, message_id=message_id)

    adapter.edit_message = fake_edit
    return edits


def _pending(adapter, message_id="msg-approval", *, components=False) -> None:
    adapter._pending_exec_approvals[message_id] = {
        "session_key": SESSION,
        "chat_id": CHAT,
        "channel_id": CHAT,
        "created_at": 0.0,
        "content": "**Command approval required**",
        "resolved": False,
        "components_enabled": components,
    }


@pytest.mark.asyncio
async def test_typing_survives_an_approval_wait(monkeypatch):
    """While a prompt is outstanding the indicator keeps refreshing, past the stale window."""
    monkeypatch.setattr(fluxer_adapter, "_TYPING_REFRESH_SECONDS", 0.01)
    monkeypatch.setattr(fluxer_adapter, "_TYPING_STALE_SECONDS", 0.05)
    adapter = _adapter()
    calls = _typing_recorder(adapter)

    await adapter.send_typing(CHAT)
    adapter._approval_chats.add(CHAT)
    # No beats arrive during the wait -- only the hold keeps it alive.
    await asyncio.sleep(0.15)
    assert len(calls) >= 4, f"indicator stopped during the wait ({len(calls)} refreshes)"

    adapter._approval_chats.discard(CHAT)
    await asyncio.sleep(0.15)
    assert CHAT not in adapter._typing_tasks, "indicator outlived the approval hold"


@pytest.mark.asyncio
async def test_expiry_edits_the_prompt_and_releases_the_hold():
    adapter = _adapter()
    edits = _edit_recorder(adapter)
    _pending(adapter)
    adapter._approval_chats.add(CHAT)

    await adapter._expire_exec_approvals(SESSION, "timeout")

    assert not adapter._pending_exec_approvals
    assert CHAT not in adapter._approval_chats
    assert len(edits) == 1
    _chat, message_id, content = edits[0]
    assert message_id == "msg-approval"
    assert "Expired" in content and "timed out" in content
    assert "Resolved" not in content


@pytest.mark.asyncio
async def test_expiry_clears_buttons_when_the_prompt_had_components(monkeypatch):
    adapter = _adapter()
    _edit_recorder(adapter)
    _pending(adapter, components=True)
    patches: list[dict] = []

    async def fake_request(method, path, **kwargs):
        if method == "PATCH":
            patches.append(kwargs.get("json") or {})
        return {}

    adapter._request = fake_request

    await adapter._expire_exec_approvals(SESSION, "timeout")

    assert {"components": []} in patches


@pytest.mark.asyncio
async def test_late_tap_never_reports_a_resolution(monkeypatch):
    """Core has nothing pending after the timeout: say expired, not "approved"."""
    # The plugin test venv has no Hermes host modules: stub the import target the
    # adapter resolves at call time, so this runs without the host checkout.
    approval = types.ModuleType("tools.approval")
    approval.resolve_gateway_approval = lambda *a, **k: 0
    tools_pkg = types.ModuleType("tools")
    tools_pkg.__path__ = []  # marks it as a package for `from tools.approval import ...`
    tools_pkg.approval = approval
    monkeypatch.setitem(sys.modules, "tools", tools_pkg)
    monkeypatch.setitem(sys.modules, "tools.approval", approval)
    adapter = _adapter()
    edits = _edit_recorder(adapter)
    _pending(adapter)

    await adapter._resolve_exec_approval_action(
        {"message_id": "msg-approval", "session_key": SESSION, "choice": "once", "channel_id": CHAT},
        user_id="user-1",
    )

    assert len(edits) == 1
    content = edits[0][2]
    assert "Expired" in content
    assert "Resolved" not in content and "approved once" not in content


@pytest.mark.asyncio
async def test_hook_expires_only_unresolved_prompts_of_that_session():
    adapter = _adapter()
    edits = _edit_recorder(adapter)

    original = fluxer_adapter._LIVE_ADAPTERS
    fluxer_adapter._LIVE_ADAPTERS = [adapter]
    try:
        _pending(adapter, "msg-live")
        adapter._pending_exec_approvals["msg-other"] = {
            "session_key": "another-session",
            "chat_id": "chan-other",
            "channel_id": "chan-other",
            "content": "other",
            "resolved": False,
        }
        adapter._pending_exec_approvals["msg-done"] = {
            "session_key": SESSION,
            "chat_id": CHAT,
            "channel_id": CHAT,
            "content": "done",
            "resolved": True,
        }
        adapter._loop = asyncio.get_running_loop()
        fluxer_adapter.on_post_approval_response(session_key=SESSION, choice="timeout")
        for _ in range(20):
            await asyncio.sleep(0.01)
            if not adapter._pending_exec_approvals.get("msg-live"):
                break
    finally:
        fluxer_adapter._LIVE_ADAPTERS = original

    assert "msg-live" not in adapter._pending_exec_approvals
    assert "msg-other" in adapter._pending_exec_approvals, "expired another session's prompt"
    assert "msg-done" in adapter._pending_exec_approvals
    assert [e[1] for e in edits] == ["msg-live"]


@pytest.mark.asyncio
async def test_hook_ignores_a_decision():
    """An approve/deny answer is handled by the tap path, never as an expiry."""
    adapter = _adapter()
    edits = _edit_recorder(adapter)
    _pending(adapter)

    original = fluxer_adapter._LIVE_ADAPTERS
    fluxer_adapter._LIVE_ADAPTERS = [adapter]
    try:
        fluxer_adapter.on_post_approval_response(session_key=SESSION, choice="once")
    finally:
        fluxer_adapter._LIVE_ADAPTERS = original

    assert "msg-approval" in adapter._pending_exec_approvals
    assert not edits
