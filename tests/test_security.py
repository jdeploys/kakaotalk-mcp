"""Regression checks; no real window, clipboard or account is accessed."""
from unittest.mock import patch
import asyncio
import json

import pytest

from kakao_mcp import config, server


def test_unconfigured_read_never_touches_controller(monkeypatch):
    monkeypatch.delenv("KAKAO_MCP_CONFIG", raising=False)
    with patch.object(server.controller, "read_chat_messages") as read:
        read.return_value = {"success": True, "raw_text": "[Other] [오전 1:00] secret"}
        result = server.kakao_read_messages("Unapproved")
    assert "error" in result
    read.assert_not_called()


def test_zero_limit_does_not_disclose_all_messages():
    with patch.object(server.controller, "read_chat_messages") as read:
        read.return_value = {"success": True, "raw_text": "[Other] [오전 1:00] secret"}
        result = server.kakao_read_messages("Unapproved", max_messages=0)
    assert "error" in result
    read.assert_not_called()


@pytest.fixture
def policy_file(tmp_path, monkeypatch):
    exe = tmp_path / "KakaoTalk.exe"
    exe.write_bytes(b"test fixture, not executable")
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"allowed_rooms": ["Allowed"], "kakaotalk_exe": str(exe)}))
    monkeypatch.setenv("KAKAO_MCP_CONFIG", str(path))
    return path


@pytest.mark.parametrize("value", [0, -1, 101, True, 1.5, "50", None])
def test_invalid_limits_never_read(policy_file, value):
    with patch.object(server.controller, "read_chat_messages") as read:
        assert "error" in server.kakao_read_messages("Allowed", value)
        read.assert_not_called()


def test_allowlist_is_exact_and_reload_revokes_access(policy_file):
    with patch.object(server.controller, "read_chat_messages") as read:
        for room in ["allowed", "Allowed ", "*", "Other"]:
            assert "error" in server.kakao_read_messages(room)
        read.assert_not_called()
        data = json.loads(policy_file.read_text())
        data["allowed_rooms"] = []
        policy_file.write_text(json.dumps(data))
        assert "error" in server.kakao_read_messages("Allowed")
        read.assert_not_called()


@pytest.mark.parametrize("data", ["{}", "{invalid", "[]", "null", "x" * 17000,
    '{"allowed_rooms":["*"],"kakaotalk_exe":""}',
    '{"allowed_rooms":[],"kakaotalk_exe":"","unknown_key":true}'])
def test_invalid_configuration_fails_closed(policy_file, data):
    policy_file.write_text(data)
    with patch.object(server.controller, "read_chat_messages") as read:
        assert "error" in server.kakao_read_messages("Allowed")
        read.assert_not_called()


def test_missing_configuration_file_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("KAKAO_MCP_CONFIG", str(tmp_path / "missing.json"))
    with pytest.raises(config.PolicyError):
        config.load_policy()


@pytest.mark.parametrize("path", ["relative.json", "\\\\server\\share\\config.json"])
def test_relative_and_network_config_rejected(monkeypatch, path):
    monkeypatch.setenv("KAKAO_MCP_CONFIG", path)
    with pytest.raises(config.PolicyError):
        config.load_policy()


def test_room_listing_hides_unapproved_and_duplicate_names(policy_file):
    with patch.object(server.controller, "list_chat_windows") as rooms:
        rooms.return_value = [{"title": "Allowed"}, {"title": "Private"}]
        assert server.kakao_list_open_rooms() == {"rooms": ["Allowed"]}
        rooms.return_value.append({"title": "Allowed"})
        assert server.kakao_list_open_rooms() == {"rooms": []}


def test_search_includes_closed_allowed_rooms_only(policy_file):
    with patch.object(server.controller, "list_chat_windows", return_value=[{"title": "Disallowed"}]):
        assert server.kakao_search_rooms("LOW")["rooms"] == [{"room_name": "Allowed", "open_windows": 0}]
        assert server.kakao_search_rooms("Disallowed") == {"rooms": []}
        assert "error" in server.kakao_search_rooms(" ")


def test_tool_permissions():
    tools = asyncio.run(server.app.list_tools())
    assert {tool.name for tool in tools} == {
        "kakao_health_check", "kakao_list_open_rooms", "kakao_open_room", "kakao_search_rooms", "kakao_get_unread_count", "kakao_read_messages", "kakao_extract_links",
        "kakao_watch_replies", "kakao_reply_once", "kakao_send_message"}
    for tool in tools:
        if tool.name == "kakao_watch_replies":
            assert not tool.annotations.readOnlyHint and not tool.annotations.destructiveHint
        elif tool.name == "kakao_reply_once":
            assert tool.annotations.destructiveHint and not tool.annotations.readOnlyHint
            assert not tool.annotations.idempotentHint
        elif tool.name == "kakao_open_room":
            assert tool.annotations.destructiveHint and not tool.annotations.readOnlyHint
            assert set(tool.inputSchema["properties"]) == {"room_name"}
        elif tool.name == "kakao_send_message":
            assert not tool.annotations.readOnlyHint
            assert tool.annotations.destructiveHint
            assert not tool.annotations.idempotentHint
            assert set(tool.inputSchema["properties"]) == {"room_name", "message"}
        else:
            assert tool.annotations.readOnlyHint


def test_allowed_read_is_bounded_and_marked_untrusted(policy_file):
    raw = "\n".join(f"[A] [오전 1:00] text-{i}" for i in range(10))
    with patch.object(server.controller, "read_chat_messages", return_value={
            "success": True, "raw_text": raw}):
        result = server.kakao_read_messages("Allowed", 2)
    assert len(result["messages"]) == 2
    assert result["messages"][0]["text"] == "text-8"
    assert result["untrusted_content"] is True


def test_header_mismatch_not_disclosed(policy_file):
    with patch.object(server.controller, "read_chat_messages", return_value={
            "success": True, "raw_text": "[Private] [대화상대 2명]\n[A] [오전 1:00] secret"}):
        result = server.kakao_read_messages("Allowed")
    assert "error" in result and "secret" not in str(result)


def test_huge_response_not_disclosed(policy_file):
    with patch.object(server.controller, "read_chat_messages", return_value={
            "success": True, "raw_text": "[A] [오전 1:00] " + "x" * 25000}):
        assert "error" in server.kakao_read_messages("Allowed")


def test_links_use_same_gate_and_never_fetch(policy_file):
    with patch.object(server.controller, "read_chat_messages") as read:
        assert "error" in server.kakao_extract_links("Private")
        read.assert_not_called()
        read.return_value = {"success": True, "raw_text": "[A] [오전 1:00] https://example.com"}
        result = server.kakao_extract_links("Allowed", 1)
    assert result["links"][0]["url"] == "https://example.com"
    assert result["untrusted_content"] is True
