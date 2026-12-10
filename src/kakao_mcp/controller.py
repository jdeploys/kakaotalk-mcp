"""Strict clipboard provenance checks; no keyboard, mouse, send or file-export API."""
import ctypes
from ctypes import wintypes
import os
import threading

import win32api
import win32clipboard
import win32con
import win32gui
import win32process

from . import config

_lock = threading.RLock()
_last_sequence: int | None = None
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalSize.restype = ctypes.c_size_t


def initialize() -> None:
    """Remember startup clipboard metadata, without reading its content."""
    global _last_sequence
    with _lock:
        _last_sequence = win32clipboard.GetClipboardSequenceNumber()


def _process_path(pid: int) -> str:
    access = win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ
    handle = win32api.OpenProcess(access, False, pid)
    try:
        return win32process.GetModuleFileNameEx(handle, 0)
    finally:
        handle.Close()


def _trusted_window(hwnd: int, executable_path: str) -> bool:
    if not executable_path or not win32gui.IsWindow(hwnd):
        return False
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    actual_path = _process_path(pid)
    return os.path.normcase(os.path.realpath(actual_path)) == os.path.normcase(
        os.path.realpath(executable_path)
    )


def list_chat_windows(executable_path: str) -> list[dict]:
    """Only windows owned by the explicitly configured executable."""
    if not executable_path:
        return []
    windows = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return True
        if win32gui.GetClassName(hwnd) != config.KAKAO_CHAT_WINDOW_CLASS:
            return True
        title = win32gui.GetWindowText(hwnd)
        if title and title != config.KAKAO_MAIN_WINDOW_TITLE:
            if _trusted_window(hwnd, executable_path):
                windows.append({"hwnd": hwnd, "title": title})
        return True

    win32gui.EnumWindows(visit, None)
    return windows


def find_chat_window(room_name: str, executable_path: str) -> int | None:
    matches = [room["hwnd"] for room in list_chat_windows(executable_path)
               if room["title"] == room_name]
    # Never guess between two rooms sharing the same display name.
    return matches[0] if len(matches) == 1 else None


def _clipboard_size() -> int:
    handle = win32clipboard.GetClipboardDataHandle(win32con.CF_UNICODETEXT)
    return _kernel32.GlobalSize(handle)


def read_chat_messages(room_name: str, executable_path: str) -> dict:
    """Consume a user-copied selection once, only from the exact verified room.

    Clipboard ownership must resolve to that room's top-level window. Some
    KakaoTalk versions use a hidden clipboard owner; these are deliberately
    rejected rather than falling back to a process-only or text-only check.
    """
    global _last_sequence
    with _lock:
        opened = False
        try:
            hwnd = find_chat_window(room_name, executable_path)
            if hwnd is None:
                return {"success": False, "error": "Allowed room is closed or ambiguous."}
            win32clipboard.OpenClipboard()
            opened = True
            sequence = win32clipboard.GetClipboardSequenceNumber()
            if _last_sequence is None:
                _last_sequence = sequence
            if sequence == _last_sequence:
                return {"success": False, "error": "Copy the desired chat messages again in KakaoTalk."}
            owner = win32clipboard.GetClipboardOwner()
            if not owner or win32gui.GetAncestor(owner, win32con.GA_ROOT) != hwnd:
                return {"success": False, "error": "Clipboard is not owned by the requested chat room."}
            if (not _trusted_window(hwnd, executable_path)
                    or win32gui.GetWindowText(hwnd) != room_name
                    or win32gui.GetClassName(hwnd) != config.KAKAO_CHAT_WINDOW_CLASS):
                return {"success": False, "error": "Chat window identity changed."}
            if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return {"success": False, "error": "Copy text messages, not files or images."}
            size = _clipboard_size()
            if not 0 < size <= (config.MAX_RAW_CHARS + 1) * 2:
                return {"success": False, "error": "Copied text is empty or too large."}
            raw = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            if not isinstance(raw, str) or not raw or len(raw) > config.MAX_RAW_CHARS:
                return {"success": False, "error": "Copied text is empty or too large."}
            if win32clipboard.GetClipboardSequenceNumber() != sequence:
                return {"success": False, "error": "Clipboard changed during reading."}
            _last_sequence = sequence
            return {"success": True, "raw_text": raw}
        except Exception:
            return {"success": False, "error": "Clipboard or window verification failed; no content returned."}
        finally:
            if opened:
                win32clipboard.CloseClipboard()
