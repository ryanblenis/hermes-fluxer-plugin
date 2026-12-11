"""Status bubbles carry SUPPRESS_NOTIFICATIONS; real answers do not."""
import pytest

import adapter


def make_adapter():
    from gateway.config import PlatformConfig
    return adapter.FluxerAdapter(PlatformConfig(enabled=True, extra={
        "bot_token": "test-only", "delivery_verification": False,
        "gateway_state_updates": False,
    }))


@pytest.mark.parametrize("text", [
    "⏳ Working — 3 min — iteration 16/150, receiving stream response",
    "⏳ Working — 12 min, terminal",
    "Working — 3 min",
    "Still working on the ticket scan…",
    "Interrupting current task",
])
def test_status_texts_are_silent(text):
    a = make_adapter()
    assert a._is_status_text(text)
    payload = a._apply_silence({"content": text}, text, None)
    assert payload["flags"] & adapter._SUPPRESS_NOTIFICATIONS_FLAG


@pytest.mark.parametrize("text", [
    "Here is the summary you asked for.",
    "Ticket 1-12082026 is fixed — forwards are restored.",
    "The ⏳ emoji appears mid-sentence here.",
])
def test_real_answers_ring(text):
    a = make_adapter()
    payload = a._apply_silence({"content": text}, text, None)
    assert "flags" not in payload


def test_metadata_can_force_silence_and_preserves_existing_flags():
    a = make_adapter()
    payload = a._apply_silence({"content": "hi", "flags": 64}, "hi", {"silent": True})
    assert payload["flags"] == 64 | adapter._SUPPRESS_NOTIFICATIONS_FLAG
