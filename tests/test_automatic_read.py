"""Reading must initiate a fresh copy rather than require user intervention."""
from unittest.mock import MagicMock
import pytest

from kakao_mcp import controller


def test_read_requests_a_fresh_copy_without_manual_clipboard_change(monkeypatch):
    gui = MagicMock()
    clip = MagicMock()
    monkeypatch.setattr(controller, "win32gui", gui)
    monkeypatch.setattr(controller, "win32clipboard", clip)
    proc = MagicMock()
    proc.GetWindowThreadProcessId.return_value = (1, 2)
    monkeypatch.setattr(controller, "win32process", proc)
    monkeypatch.setattr(controller, "find_chat_window", lambda *args: 10)
    monkeypatch.setattr(controller, "_trusted_window", lambda *args: True)
    monkeypatch.setattr(controller, "_clipboard_size", lambda: 200)
    monkeypatch.setattr(controller, "_last_sequence", 3, raising=False)
    clip.GetClipboardSequenceNumber.return_value = 3
    clip.GetClipboardData.return_value = "[A] [오전 1:00] Fresh"
    gui.GetAncestor.return_value = 10
    gui.GetWindowText.return_value = "Allowed"
    gui.GetClassName.return_value = "EVA_Window_Dblclk"
    copy = MagicMock(side_effect=lambda *args: setattr(clip.GetClipboardSequenceNumber, "return_value", 4))
    monkeypatch.setattr(controller, "_find_message_list", lambda hwnd: 20, raising=False)
    monkeypatch.setattr(controller, "_copy_chat_selection", copy, raising=False)
    result = controller.read_chat_messages("Allowed", "trusted.exe")
    assert result["success"], result
    copy.assert_called_once_with(20, 3)


@pytest.fixture
def copy_api(monkeypatch):
    mocks = {}
    for name in ("win32gui", "win32api", "win32process", "win32clipboard"):
        mocks[name] = MagicMock()
        monkeypatch.setattr(controller, name, mocks[name])
    api = mocks["win32api"]
    api.GetAsyncKeyState.return_value = 0
    api.GetCurrentThreadId.return_value = 1
    api.GetKeyboardState.return_value = bytes(256)
    api.MapVirtualKey.return_value = 1
    mocks["win32process"].GetWindowThreadProcessId.return_value = (2, 30)
    mocks["win32clipboard"].GetClipboardSequenceNumber.return_value = 4
    setter = MagicMock()
    monkeypatch.setattr(controller, "_set_keyboard_state", setter)
    monkeypatch.setattr(controller.time, "sleep", lambda _: None)
    return mocks, setter


def test_copy_only_targets_message_list_and_restores_key_state(copy_api):
    mocks, setter = copy_api
    controller._copy_chat_selection(20, 3)
    posted = mocks["win32gui"].PostMessage.call_args_list
    assert [call.args[2] for call in posted] == [ord("A"), ord("A"), ord("C"), ord("C")]
    assert all(call.args[0] == 20 for call in posted)
    assert setter.call_args_list[0].args[0][17] == 0x80
    assert setter.call_args_list[-1].args[0] == bytes(256)
    assert mocks["win32process"].AttachThreadInput.call_args_list[-1].args == (1, 2, False)


def test_copy_timeout_restores_state_and_detaches(copy_api, monkeypatch):
    mocks, setter = copy_api
    mocks["win32clipboard"].GetClipboardSequenceNumber.return_value = 3
    monkeypatch.setattr(controller.time, "monotonic", MagicMock(side_effect=[0, 2]))
    with pytest.raises(TimeoutError):
        controller._copy_chat_selection(20, 3)
    assert setter.call_args_list[-1].args[0] == bytes(256)
    assert mocks["win32process"].AttachThreadInput.call_args_list[-1].args == (1, 2, False)


def test_post_failure_restores_state_and_detaches(copy_api):
    mocks, setter = copy_api
    mocks["win32gui"].PostMessage.side_effect = OSError("queue failure")
    with pytest.raises(OSError):
        controller._copy_chat_selection(20, 3)
    assert setter.call_args_list[-1].args[0] == bytes(256)
    assert mocks["win32process"].AttachThreadInput.call_args_list[-1].args == (1, 2, False)


def test_user_held_modifiers_block_copy_without_interference(copy_api):
    mocks, setter = copy_api
    mocks["win32api"].GetAsyncKeyState.return_value = 0x8000
    with pytest.raises(ValueError):
        controller._copy_chat_selection(20, 3)
    mocks["win32gui"].PostMessage.assert_not_called()
    mocks["win32process"].AttachThreadInput.assert_not_called()
    setter.assert_not_called()


@pytest.mark.parametrize("root,owner_pid,trusted,expected", [
    (10, 30, True, True), (99, 30, True, True),
    (98, 30, True, False), (99, 31, True, False), (99, 30, False, False),
])
def test_owner_must_be_requested_room_or_verified_same_process_main(copy_api, monkeypatch, root, owner_pid, trusted, expected):
    mocks, _ = copy_api
    gui = mocks["win32gui"]
    gui.GetAncestor.return_value = root
    gui.FindWindow.return_value = 99
    mocks["win32process"].GetWindowThreadProcessId.side_effect = lambda h: (2, 30 if h == 10 else owner_pid)
    monkeypatch.setattr(controller, "_trusted_window", lambda *args: trusted)
    assert controller._expected_clipboard_owner(50, 10, "exe") is expected


def test_message_list_lookup_excludes_composer_and_requires_unique_match(copy_api):
    mocks, _ = copy_api
    gui = mocks["win32gui"]
    gui.GetAncestor.return_value = 10
    gui.GetClassName.side_effect = lambda h: "RICHEDIT50W" if h == 11 else "EVA_VH_ListControl_Dblclk"
    gui.EnumChildWindows.side_effect = lambda parent, cb, data: [cb(h, data) for h in [11, 12]]
    assert controller._find_message_list(10) == 12
    gui.EnumChildWindows.side_effect = lambda parent, cb, data: [cb(h, data) for h in [11, 12, 13]]
    with pytest.raises(ValueError):
        controller._find_message_list(10)
