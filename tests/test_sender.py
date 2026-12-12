"""Consent and dispatch tests. All GUI/window-message boundaries are mocked."""
import asyncio
import ctypes
import json
import threading
from unittest.mock import MagicMock

import pytest

from kakao_mcp import approval, config, sender, server


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(sender, "_send_lock", threading.Lock())
    monkeypatch.setattr(sender, "_last_prompt", float("-inf"))
    monkeypatch.setattr(sender, "win32gui", MagicMock())
    monkeypatch.setattr(sender, "win32process", MagicMock())
    monkeypatch.setattr(sender, "_send_message", MagicMock(side_effect=AssertionError("Unexpected Win32 call")))
    monkeypatch.setattr(approval, "confirm_send", MagicMock(return_value=False))


@pytest.fixture
def prepared(monkeypatch):
    target = sender.Target("Allowed", "C:/KakaoTalk.exe", 10, 20, 30)
    policy = MagicMock(return_value=config.Policy(frozenset({"Allowed"}), target.executable, True))
    resolve = MagicMock(return_value=target)
    draft = MagicMock(return_value="")
    dispatch = MagicMock(return_value={"status": "submission_attempted"})
    for name, value in [("_policy", policy), ("_resolve_target", resolve),
                        ("_input_text", draft), ("_dispatch", dispatch)]:
        monkeypatch.setattr(sender, name, value)
    return policy, resolve, draft, dispatch


def call(message="안녕하세요", room="Allowed", cancelled=None):
    return sender.send_text(room, message, cancelled or threading.Event())


def test_default_policy_blocks_before_approval(monkeypatch):
    monkeypatch.delenv("KAKAO_MCP_CONFIG", raising=False)
    assert call()["status"] == "blocked"
    approval.confirm_send.assert_not_called()


def test_explicit_disabled_policy_blocks(monkeypatch):
    monkeypatch.setattr(config, "load_policy", lambda: config.Policy(frozenset({"Allowed"}), "exe", False))
    assert call()["status"] == "blocked"
    approval.confirm_send.assert_not_called()


@pytest.mark.parametrize("message", ["", " ", "x" * 2001, "hidden\x00", "rtl\u202e", "\t", "\ud800", None])
def test_invalid_text_never_prompts_or_dispatches(prepared, message):
    assert call(message)["status"] == "blocked"
    approval.confirm_send.assert_not_called()
    prepared[3].assert_not_called()


def test_room_with_invisible_controls_rejected(prepared):
    assert call(room="Allowed\u200b")["status"] == "blocked"
    approval.confirm_send.assert_not_called()


def test_cancel_never_mutates_chat(prepared):
    assert call()["status"] == "cancelled"
    prepared[3].assert_not_called()


def test_exact_body_and_room_displayed_and_sent_once(prepared):
    approval.confirm_send.return_value = True
    message = "첫째 줄\n둘째 줄 😀"
    assert call(message)["status"] == "submission_attempted"
    assert approval.confirm_send.call_args.args[:2] == ("Allowed", message)
    assert prepared[3].call_args.args[:2] == (prepared[1].return_value, message)
    prepared[3].assert_called_once()


def test_second_request_needs_a_new_approval(prepared, monkeypatch):
    monkeypatch.setattr(sender.time, "monotonic", MagicMock(side_effect=[100, 101, 120, 121]))
    approval.confirm_send.return_value = True
    assert call()["status"] == "submission_attempted"
    assert call()["status"] == "submission_attempted"
    assert approval.confirm_send.call_count == 2


def test_prompt_rate_limit_includes_rejections(prepared):
    assert call()["status"] == "cancelled"
    assert call()["status"] == "blocked"
    approval.confirm_send.assert_called_once()


def test_busy_request_does_not_queue(prepared):
    sender._send_lock.acquire()
    try:
        assert call()["status"] == "blocked"
    finally:
        sender._send_lock.release()
    approval.confirm_send.assert_not_called()


def test_existing_draft_is_not_replaced(prepared):
    prepared[2].return_value = "my unsent draft"
    assert call()["status"] == "blocked"
    approval.confirm_send.assert_not_called()
    prepared[3].assert_not_called()


def test_expired_approval_does_not_dispatch(prepared, monkeypatch):
    monkeypatch.setattr(sender.time, "monotonic", MagicMock(side_effect=[100, 221]))
    approval.confirm_send.return_value = True
    assert call()["status"] == "blocked"
    prepared[3].assert_not_called()


def test_revocation_while_dialog_open_does_not_dispatch(prepared):
    prepared[0].side_effect = [prepared[0].return_value, config.PolicyError("revoked")]
    approval.confirm_send.return_value = True
    assert call()["status"] == "blocked"
    prepared[3].assert_not_called()


def test_changed_window_does_not_receive_approved_message(prepared):
    prepared[1].side_effect = [prepared[1].return_value,
                               sender.Target("Allowed", "C:/KakaoTalk.exe", 11, 21, 31)]
    approval.confirm_send.return_value = True
    assert call()["status"] == "blocked"
    prepared[3].assert_not_called()


def test_cancelled_request_cannot_use_ui_approval(prepared):
    event = threading.Event()
    def confirm(*_):
        event.set()
        return True
    approval.confirm_send.side_effect = confirm
    assert call(cancelled=event)["status"] == "blocked"
    prepared[3].assert_not_called()


def test_missing_gui_fails_closed_without_private_error(prepared):
    approval.confirm_send.side_effect = RuntimeError("private detail")
    result = call()
    assert result["status"] == "blocked" and "private detail" not in str(result)
    prepared[3].assert_not_called()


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
    assert [args.args[1] for args in send.call_args_list] == [sender.win32con.WM_SETTEXT]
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
    assert send.call_count == 1
    sender.win32gui.PostMessage.assert_not_called()


def test_ambiguous_send_timeout_never_retries(dispatch_setup):
    target, _, send = dispatch_setup
    sender.win32gui.PostMessage.side_effect = [None, OSError("unknown")]
    result = sender._dispatch(target, "approved", lambda: None)
    assert result["status"] == "delivery_unknown"
    assert result["delivery_confirmed"] is False
    assert send.call_count == 1
    assert sender.win32gui.PostMessage.call_count == 2


def test_revocation_after_insertion_prevents_enter(dispatch_setup):
    target, _, send = dispatch_setup
    reauthorize = MagicMock(side_effect=[None, config.PolicyError("revoked")])
    assert sender._dispatch(target, "approved", reauthorize)["status"] == "draft_only"
    assert send.call_count == 1
    sender.win32gui.PostMessage.assert_not_called()


def test_async_cancellation_reaches_approval_worker(monkeypatch):
    started = threading.Event()
    stopped = threading.Event()
    def worker(room, message, cancelled):
        started.set()
        if cancelled.wait(2):
            stopped.set()
        return {"status": "cancelled"}
    monkeypatch.setattr(sender, "send_text", worker)
    async def run():
        task = asyncio.create_task(server.kakao_send_message("Allowed", "body"))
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


def test_literal_prompt_requires_explicit_replacement_consent(prepared):
    prepared[2].return_value = "메시지 입력"
    assert call()["status"] == "cancelled"
    assert approval.confirm_send.call_args.kwargs == {"replace_prompt": True}
    prepared[3].assert_not_called()


def test_prompt_changed_while_approving_is_preserved(dispatch_setup):
    target, draft, send = dispatch_setup
    draft.side_effect = ["new draft"]
    assert sender._dispatch(target, "approved", lambda: None, "메시지 입력")["status"] == "blocked"
    send.assert_not_called()
