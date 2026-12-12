import json
import threading
import time
from unittest.mock import Mock

import pytest

from kakao_mcp import config, sender


@pytest.fixture
def scope(tmp_path, monkeypatch):
    exe = tmp_path / "KakaoTalk.exe"
    exe.touch()
    path = tmp_path / "config.json"
    data = {"allowed_rooms": ["Room"], "kakaotalk_exe": str(exe), "send_enabled": True,
            "reply_to": {"room": "Room", "sender": "A", "until": int(time.time())+60}}
    path.write_text(json.dumps(data))
    monkeypatch.setenv("KAKAO_MCP_CONFIG", str(path))
    monkeypatch.setattr(sender, "_input_text", lambda edit: "")
    target = sender.Target("Room", str(exe), 1, 2, 3)
    monkeypatch.setattr(sender, "_resolve_target", lambda *args: target)
    raw = "[A] [오전 9:00] hello"
    read = Mock(return_value={"success": True, "raw_text": raw})
    monkeypatch.setattr(sender.controller, "read_chat_messages", read)
    dispatch = Mock(return_value={"status": "submission_attempted"})
    monkeypatch.setattr(sender, "_dispatch", dispatch)
    return path, data, read, dispatch, raw


def reply(raw, room="Room"):
    return sender.reply_once(room, "hi", sender.context_id(raw), threading.Event())


def test_only_once(scope):
    _, _, _, dispatch, raw = scope
    assert reply(raw)["status"] == "submission_attempted"
    assert reply(raw)["status"] == "blocked"
    dispatch.assert_called_once()


def test_queued_text_still_in_editor_is_not_success(scope, monkeypatch):
    _, _, _, dispatch, raw = scope
    monkeypatch.setattr(sender, "_input_text", Mock(side_effect=["", "hi"]))
    assert reply(raw)["status"] == "draft_remaining"
    assert dispatch.call_count == 1


def test_changed_or_other_sender(scope):
    _, _, read, dispatch, raw = scope
    assert reply(raw, "Other")["status"] == "blocked"
    read.return_value["raw_text"] = raw.replace("[A]", "[B]")
    assert reply(raw)["status"] == "blocked"
    assert reply(read.return_value["raw_text"])["status"] == "blocked"
    dispatch.assert_not_called()


@pytest.mark.parametrize("case", ["expired", "extra_room", "wrong_room", "disabled", "no_rule"])
def test_invalid_scope(scope, case):
    path, data, _, dispatch, raw = scope
    if case == "expired":
        data["reply_to"]["until"] = 1
    if case == "extra_room":
        del data["reply_to"]["until"]
        data["allowed_rooms"].append("Other")
        path.write_text(json.dumps(data))
        assert config.load_policy().reply_room == "Room"
        assert reply(raw, "Other")["status"] == "blocked"
        dispatch.assert_not_called()
        assert reply(raw)["status"] == "submission_attempted"
        return
    if case == "wrong_room":
        data["reply_to"]["room"] = "Other"
    if case == "disabled":
        data["send_enabled"] = False
    if case == "no_rule":
        del data["reply_to"]
    path.write_text(json.dumps(data))
    assert reply(raw)["status"] == "blocked"
    dispatch.assert_not_called()



def test_finish_requires_prior_attempt_and_exact_draft(scope, monkeypatch):
    path, _, _, dispatch, raw = scope
    monkeypatch.setattr(sender, "_input_text", lambda edit: "hi")
    def finish():
        return sender.reply_once("Room", "hi", sender.context_id(raw), threading.Event(), finish_draft=True)
    assert finish()["status"] == "blocked"
    (path.parent / "reply-receipts" / sender.context_id(raw)).touch()
    monkeypatch.setattr(sender, "_input_text", lambda edit: "other")
    assert finish()["status"] == "blocked"
    monkeypatch.setattr(sender, "_input_text", lambda edit: "hi")
    assert finish()["status"] == "draft_remaining"
    assert finish()["status"] == "blocked"
    dispatch.assert_called_once()
