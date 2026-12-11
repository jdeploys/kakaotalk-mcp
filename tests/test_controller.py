"""No test is permitted to touch real Windows UI or clipboard content."""
from unittest.mock import MagicMock

import pytest

from kakao_mcp import config, controller


@pytest.fixture(autouse=True)
def windows(monkeypatch):
    mocks = {}
    for name in ("win32gui", "win32api", "win32process", "win32clipboard", "_kernel32"):
        mocks[name] = MagicMock()
        monkeypatch.setattr(controller, name, mocks[name])
    mocks["win32process"].GetWindowThreadProcessId.return_value = (1, 2)
    mocks["win32gui"].FindWindow.return_value = 0
    return mocks


@pytest.fixture
def copied_chat(monkeypatch, windows):
    monkeypatch.setattr(controller, "find_chat_window", lambda *args: 123)
    monkeypatch.setattr(controller, "_find_message_list", lambda *args: 124)
    monkeypatch.setattr(controller, "_trusted_window", lambda *args: True)
    gui = windows["win32gui"]
    gui.GetAncestor.return_value = 123
    gui.GetWindowText.return_value = "Allowed"
    gui.GetClassName.return_value = config.KAKAO_CHAT_WINDOW_CLASS
    clip = windows["win32clipboard"]
    clip.GetClipboardSequenceNumber.return_value = 10
    def copy(*_):
        clip.GetClipboardSequenceNumber.return_value += 1
    monkeypatch.setattr(controller, "_copy_chat_selection", MagicMock(side_effect=copy))
    clip.GetClipboardOwner.return_value = 124
    clip.IsClipboardFormatAvailable.return_value = True
    clip.GetClipboardData.return_value = "[Alice] [오전 10:00] Hello"
    windows["_kernel32"].GlobalSize.return_value = 100
    return clip


def test_each_read_automatically_copies_fresh_chat(copied_chat):
    first = controller.read_chat_messages("Allowed", "trusted.exe")
    second = controller.read_chat_messages("Allowed", "trusted.exe")
    assert first["success"] and "Hello" in first["raw_text"]
    assert second["success"]
    assert copied_chat.GetClipboardData.call_count == 2
    assert controller._copy_chat_selection.call_count == 2
    copied_chat.EmptyClipboard.assert_not_called()
    copied_chat.SetClipboardData.assert_not_called()
    assert copied_chat.CloseClipboard.call_count == 2


def test_failed_copy_never_returns_stale_clipboard(copied_chat):
    controller._copy_chat_selection.side_effect = None
    copied_chat.GetClipboardSequenceNumber.return_value = 10
    assert not controller.read_chat_messages("Allowed", "trusted.exe")["success"]
    copied_chat.GetClipboardData.assert_not_called()


def test_other_room_or_app_clipboard_never_read(copied_chat, windows):
    windows["win32gui"].GetAncestor.return_value = 999
    assert not controller.read_chat_messages("Allowed", "trusted.exe")["success"]
    copied_chat.GetClipboardData.assert_not_called()


def test_changed_process_never_read(copied_chat, monkeypatch):
    monkeypatch.setattr(controller, "_trusted_window", lambda *args: False)
    assert not controller.read_chat_messages("Allowed", "trusted.exe")["success"]
    copied_chat.GetClipboardData.assert_not_called()


def test_renamed_window_never_read(copied_chat, windows):
    windows["win32gui"].GetWindowText.return_value = "Different"
    assert not controller.read_chat_messages("Allowed", "trusted.exe")["success"]
    copied_chat.GetClipboardData.assert_not_called()


def test_oversized_clipboard_rejected_before_loading(copied_chat, windows):
    windows["_kernel32"].GlobalSize.return_value = 2_000_000
    assert not controller.read_chat_messages("Allowed", "trusted.exe")["success"]
    copied_chat.GetClipboardData.assert_not_called()


def test_nontext_clipboard_rejected(copied_chat):
    copied_chat.IsClipboardFormatAvailable.return_value = False
    assert not controller.read_chat_messages("Allowed", "trusted.exe")["success"]
    copied_chat.GetClipboardData.assert_not_called()


def test_clipboard_race_fails_closed(copied_chat):
    copied_chat.GetClipboardSequenceNumber.side_effect = [10, 11, 12]
    result = controller.read_chat_messages("Allowed", "trusted.exe")
    assert not result["success"] and "raw_text" not in result


def test_private_exception_is_not_returned(copied_chat):
    copied_chat.GetClipboardData.side_effect = RuntimeError("private-token")
    result = controller.read_chat_messages("Allowed", "trusted.exe")
    assert not result["success"] and "private-token" not in str(result)
    copied_chat.CloseClipboard.assert_called_once()


def test_open_failure_does_not_close_unowned_clipboard(copied_chat):
    copied_chat.OpenClipboard.side_effect = RuntimeError("busy")
    assert not controller.read_chat_messages("Allowed", "trusted.exe")["success"]
    copied_chat.CloseClipboard.assert_not_called()


def test_duplicate_titles_are_rejected(monkeypatch):
    monkeypatch.setattr(controller, "list_chat_windows", lambda _: [
        {"hwnd": 1, "title": "Allowed"}, {"hwnd": 2, "title": "Allowed"}])
    assert controller.find_chat_window("Allowed", "trusted.exe") is None


def test_same_class_in_wrong_executable_is_excluded(windows, monkeypatch):
    gui = windows["win32gui"]
    gui.IsWindowVisible.return_value = True
    gui.GetClassName.return_value = config.KAKAO_CHAT_WINDOW_CLASS
    gui.GetWindowText.return_value = "Allowed"
    gui.EnumWindows.side_effect = lambda callback, data: callback(123, data)
    windows["win32process"].GetWindowThreadProcessId.return_value = (1, 2)
    monkeypatch.setattr(controller, "_process_path", lambda _: "C:/other/KakaoTalk.exe")
    assert controller.list_chat_windows("C:/trusted/KakaoTalk.exe") == []


def test_process_handle_closed_on_query_failure(windows):
    windows["win32process"].GetModuleFileNameEx.side_effect = RuntimeError("denied")
    with pytest.raises(RuntimeError):
        controller._process_path(123)
    windows["win32api"].OpenProcess.return_value.Close.assert_called_once()
