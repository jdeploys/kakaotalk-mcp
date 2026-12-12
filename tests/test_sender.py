"""Consent and dispatch tests. All GUI/window-message boundaries are mocked."""
import asyncio
import ctypes
import json
import threading
from unittest.mock import MagicMock

import pytest

from kakao_mcp import config, sender, server


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(sender, "_send_lock", threading.Lock())
    monkeypatch.setattr(sender, "win32gui", MagicMock())
    monkeypatch.setattr(sender, "win32process", MagicMock())
    monkeypatch.setattr(sender, "_send_message", MagicMock(side_effect=AssertionError("Unexpected Win32 call")))


@pytest.mark.parametrize("value", ["", " ", "x"*2001, "a\x00", "a\u202e", None])
def test_invalid_text(value):
    with pytest.raises(config.PolicyError):
        sender._validate_text("Allowed", value)


@pytest.fixture
def dispatch_setup(monkeypatch):
    target = sender.Target("Allowed", "C:/KakaoTalk.exe", 10, 20, 30)
    draft = MagicMock(side_effect=["", "approved", "approved", ""])
    send = MagicMock(return_value=1)
    monkeypatch.setattr(sender, "_input_text", draft)
    monkeypatch.setattr(sender, "_message", send)
    return target, draft, send


def test_dispatch_only_targets_verified_input_once(dispatch_setup):
    target, _, send = dispatch_setup
    result = sender._dispatch(target, "approved", lambda: None)
    assert result == {"status": "submission_attempted",
                      "delivery_confirmed": False,
                      "message": "Submission queued once. Check KakaoTalk; do not automatically retry."}
    assert [args.args[1] for args in send.call_args_list] == [sender.win32con.EM_SETSEL, sender.win32con.EM_REPLACESEL]
    assert all(args.args[0] == target.edit for args in send.call_args_list)
    posted = sender.win32gui.PostMessage.call_args_list
    assert [args.args[1] for args in posted] == [sender.win32con.WM_KEYDOWN, sender.win32con.WM_KEYUP]
    assert all(args.args[0] == target.edit for args in posted)


def test_dispatch_rechecks_draft_after_approval(dispatch_setup):
    target, draft, send = dispatch_setup
    draft.side_effect = ["new draft"]
    assert sender._dispatch(target, "approved", lambda: None)["status"] == "blocked"
    send.assert_not_called()
    sender.win32gui.PostMessage.assert_not_called()


@pytest.mark.parametrize("values", [["", "wrong"], ["", "approved", "changed"]])
def test_mismatched_or_changed_draft_never_gets_enter(dispatch_setup, values):
    target, draft, send = dispatch_setup
    draft.side_effect = values
    assert sender._dispatch(target, "approved", lambda: None)["status"] == "draft_only"
    assert send.call_count == 2
    sender.win32gui.PostMessage.assert_not_called()


def test_ambiguous_send_timeout_never_retries(dispatch_setup):
    target, _, send = dispatch_setup
    sender.win32gui.PostMessage.side_effect = [None, OSError("unknown")]
    result = sender._dispatch(target, "approved", lambda: None)
    assert result["status"] == "delivery_unknown"
    assert result["delivery_confirmed"] is False
    assert send.call_count == 2
    assert sender.win32gui.PostMessage.call_count == 2


def test_revocation_after_insertion_prevents_enter(dispatch_setup):
    target, _, send = dispatch_setup
    reauthorize = MagicMock(side_effect=[None, config.PolicyError("revoked")])
    assert sender._dispatch(target, "approved", reauthorize)["status"] == "draft_only"
    assert send.call_count == 2
    sender.win32gui.PostMessage.assert_not_called()


def test_async_cancellation_reaches_reply_worker(monkeypatch):
    started = threading.Event()
    stopped = threading.Event()
    def worker(room, message, context, cancelled, **kwargs):
        started.set()
        if cancelled.wait(2):
            stopped.set()
        return {"status": "cancelled"}
    monkeypatch.setattr(sender, "reply_once", worker)
    async def run():
        task = asyncio.create_task(server.kakao_reply_once("Allowed", "body", "context"))
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(stopped.wait, 2)
    asyncio.run(run())


@pytest.mark.parametrize("value", [1, "true", None, []])
def test_send_enabled_requires_a_boolean(tmp_path, monkeypatch, value):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"allowed_rooms": [], "kakaotalk_exe": "", "send_enabled": value}))
    monkeypatch.setenv("KAKAO_MCP_CONFIG", str(path))
    with pytest.raises(config.PolicyError):
        config.load_policy()


@pytest.mark.parametrize("children,pid,root,accepted", [
    ([20], 30, 10, True), ([20, 21], 30, 10, False),
    ([20], 31, 10, False), ([20], 30, 11, False), ([], 30, 10, False),
])
def test_target_requires_one_input_in_same_process_and_room(monkeypatch, children, pid, root, accepted):
    monkeypatch.setattr(sender.controller, "find_chat_window", lambda *args: 10)
    sender.win32process.GetWindowThreadProcessId.side_effect = lambda hwnd: (1, 30 if hwnd == 10 else pid)
    sender.win32gui.GetClassName.return_value = "RICHEDIT50W"
    sender.win32gui.IsWindowVisible.return_value = True
    sender.win32gui.IsWindowEnabled.return_value = True
    sender.win32gui.GetAncestor.return_value = root
    def enum(callback_parent, callback, data):
        for child in children:
            callback(child, data)
    sender.win32gui.EnumChildWindows.side_effect = enum
    if accepted:
        assert sender._resolve_target("Allowed", "exe").edit == 20
    else:
        with pytest.raises(config.PolicyError):
            sender._resolve_target("Allowed", "exe")


def test_window_messages_use_bounded_timeout_and_result_pointer():
    def native(hwnd, msg, wparam, lparam, flags, timeout, result):
        assert hwnd == 20 and timeout == 1000
        assert flags & sender.win32con.SMTO_ABORTIFHUNG
        ctypes.cast(result, ctypes.POINTER(ctypes.c_size_t))[0] = 3
        return 1
    sender._send_message.side_effect = native
    assert sender._message(20, sender.win32con.WM_GETTEXTLENGTH) == 3


def test_failed_native_message_never_looks_successful():
    sender._send_message.side_effect = None
    sender._send_message.return_value = 0
    with pytest.raises(OSError):
        sender._message(20, sender.win32con.WM_KEYDOWN)


def test_input_read_uses_unicode_buffer_and_preserves_body(monkeypatch):
    def send(edit, msg, wparam=0, lparam=0):
        if msg == sender.win32con.WM_GETTEXTLENGTH:
            return 3
        value = ctypes.create_unicode_buffer("안녕!")
        ctypes.memmove(lparam, value, ctypes.sizeof(value))
        return 3
    monkeypatch.setattr(sender, "_message", send)
    assert sender._input_text(20) == "안녕!"


def test_prompt_changed_while_approving_is_preserved(dispatch_setup):
    target, draft, send = dispatch_setup
    draft.side_effect = ["new draft"]
    assert sender._dispatch(target, "approved", lambda: None, "메시지 입력")["status"] == "blocked"
    send.assert_not_called()
