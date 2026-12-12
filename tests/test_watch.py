from unittest.mock import Mock

import pytest

from kakao_mcp import config, server, watch


@pytest.fixture
def feed(tmp_path, monkeypatch):
    monkeypatch.setenv("KAKAO_MCP_CONFIG", str(tmp_path / "policy.json"))
    policy = config.Policy(frozenset({"Room"}), "exe", True, "A", 2**62, "Room")
    monkeypatch.setattr(config, "load_policy", lambda: policy)
    monkeypatch.setattr(watch.controller, "find_chat_window", lambda *args: 1)
    monkeypatch.setattr(watch, "_frame", lambda hwnd: None)
    messages = [{"sender": "A", "time": "1", "text": "old-private"}]
    read = Mock(return_value={"messages": messages, "context_id": "abc", "untrusted_content": True})
    monkeypatch.setattr(server, "_read", read)
    return messages, read


def poll():
    return server.kakao_watch_replies("Room", "A")


def test_baseline_other_speaker_new_and_duplicate(feed, tmp_path):
    msgs, read = feed
    assert poll() == {"status": "initialized"}
    assert poll() == {"status": "unchanged"}
    msgs.append(dict(sender="B", time="2", text="question"))
    assert poll() == {"status": "other_sender"}
    msgs.append(dict(sender="A", time="3", text="new-private"))
    assert poll()["status"] == "new_reply"
    assert poll() == {"status": "unchanged"}
    assert "private" not in next(tmp_path.glob("watch*")).read_text()


def test_wrong_scope_and_unchanged_frame_skip_copy(feed, monkeypatch):
    msgs, read = feed
    assert server.kakao_watch_replies("Room", "B")["status"] == "blocked"
    assert server.kakao_watch_replies("Other", "A")["status"] == "blocked"
    read.assert_not_called()
    monkeypatch.setattr(watch, "_frame", lambda hwnd: "stable")
    assert poll()["status"] == "initialized"
    assert poll()["status"] == "unchanged"
    assert read.call_count == 1


def test_history_gap_and_failed_read(feed):
    msgs, read = feed
    poll()
    msgs[:] = [dict(sender="A", time="9", text="older")]
    assert poll() == {"status": "resynced"}
    read.side_effect = [{"error": "busy"}, read.return_value]
    msgs.append(dict(sender="A", time="10", text="later"))
    assert poll() == {"status": "unavailable"}
    assert poll()["status"] == "new_reply"
