"""Public registrations must be declared for plugin discovery and audit."""
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_manifest_declares_the_thread_title_hook():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    hooks = manifest.get("provides_hooks") or []
    assert "pre_command" in hooks
    # Approval prompts time out without a core-side message id: the manifest has
    # to declare the observer hook or the prompt stays live after the wait ends.
    assert "post_approval_response" in hooks


def test_manifest_declares_all_read_only_agent_tools():
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert set(manifest.get("provides_tools", [])) == {
        "flux_recall", "flux_search", "flux_members", "flux_audit",
    }
