"""Automatic scoped chat copying with fresh clipboard provenance checks."""
import ctypes
from ctypes import wintypes
import os
import threading
import time

import win32api
import win32clipboard
import win32con
import win32gui
import win32process

from . import config

_lock = threading.RLock()
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalSize.restype = ctypes.c_size_t
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SetKeyboardState.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
_user32.SetKeyboardState.restype = wintypes.BOOL


def initialize() -> None:
    """No pre-existing clipboard contents are needed at startup."""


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


def _find_message_list(hwnd: int) -> int:
    """Require the exact message-list class, root and owning process."""
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    matches = []

    def visit(child, _):
        if (win32gui.GetClassName(child) == "EVA_VH_ListControl_Dblclk"
                and win32gui.GetAncestor(child, win32con.GA_ROOT) == hwnd
                and win32process.GetWindowThreadProcessId(child)[1] == pid):
            matches.append(child)
        return True

    win32gui.EnumChildWindows(hwnd, visit, None)
    if len(matches) != 1:
        raise ValueError("A unique message-list control is required")
    return matches[0]


def _set_keyboard_state(value: bytes) -> None:
    state = (ctypes.c_ubyte * 256).from_buffer_copy(value)
    if not _user32.SetKeyboardState(state):
        raise OSError("Unable to set target input state")


def _copy_chat_selection(list_hwnd: int, previous_sequence: int) -> None:
    """Ask only the verified list to select/copy; no focus or global key events.

    The official app performs a normal clipboard copy. Prior clipboard content is
    not read or exported. Its replacement is a documented side effect of reading.
    """
    if any(win32api.GetAsyncKeyState(key) & 0x8000 for key in (16, 17, 18, 91, 92)):
        raise ValueError("Release modifier keys before reading")
    # AttachThreadInput requires our thread to have a message queue.
    win32gui.PeekMessage(0, 0, 0, win32con.PM_NOREMOVE)
    own_thread = win32api.GetCurrentThreadId()
    target_thread = win32process.GetWindowThreadProcessId(list_hwnd)[0]
    win32process.AttachThreadInput(own_thread, target_thread, True)
    original = None
    try:
        original = bytes(win32api.GetKeyboardState())
        pressed = bytearray(original)
        pressed[win32con.VK_CONTROL] |= 0x80
        _set_keyboard_state(bytes(pressed))
        for key in (ord("A"), ord("C")):
            param = 1 | ((win32api.MapVirtualKey(key, 0) & 0xFF) << 16)
            win32gui.PostMessage(list_hwnd, win32con.WM_KEYDOWN, key, param)
            win32gui.PostMessage(list_hwnd, win32con.WM_KEYUP, key, param | 0xC0000000)
            time.sleep(0.02)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if win32clipboard.GetClipboardSequenceNumber() != previous_sequence:
                return
            time.sleep(0.01)
        raise TimeoutError("KakaoTalk did not copy the requested chat")
    finally:
        try:
            if original is not None:
                _set_keyboard_state(original)
        finally:
            win32process.AttachThreadInput(own_thread, target_thread, False)


def _expected_clipboard_owner(owner: int, room_hwnd: int, executable: str) -> bool:
    if not owner or not _trusted_window(owner, executable):
        return False
    if win32process.GetWindowThreadProcessId(owner)[1] != win32process.GetWindowThreadProcessId(room_hwnd)[1]:
        return False
    root = win32gui.GetAncestor(owner, win32con.GA_ROOT)
    if root == room_hwnd:
        return True
    # Current KakaoTalk assigns copies from chat lists to its main window.
    # Accept that specific root only, not arbitrary windows in the same process.
    main = win32gui.FindWindow(config.KAKAO_CHAT_WINDOW_CLASS, config.KAKAO_MAIN_WINDOW_TITLE)
    return bool(main and root == main and _trusted_window(main, executable))


def _open_clipboard_for_read() -> None:
    deadline = time.monotonic() + 0.5
    while True:
        try:
            win32clipboard.OpenClipboard()
            return
        except Exception:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def read_chat_messages(room_name: str, executable_path: str) -> dict:
    """Copy and read the allowed open room without requiring manual copying.

    A fresh copy must belong to the verified room or the verified main window
    in that same KakaoTalk process. Unknown clipboard owners are rejected.
    """
    with _lock:
        opened = False
        try:
            hwnd = find_chat_window(room_name, executable_path)
            if hwnd is None:
                return {"success": False, "error": "Allowed room is closed or ambiguous."}
            list_hwnd = _find_message_list(hwnd)
            previous_sequence = win32clipboard.GetClipboardSequenceNumber()
            _copy_chat_selection(list_hwnd, previous_sequence)
            _open_clipboard_for_read()
            opened = True
            sequence = win32clipboard.GetClipboardSequenceNumber()
            if sequence == previous_sequence:
                return {"success": False, "error": "KakaoTalk did not produce a fresh chat copy."}
            owner = win32clipboard.GetClipboardOwner()
            if not _expected_clipboard_owner(owner, hwnd, executable_path):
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
            if find_chat_window(room_name, executable_path) != hwnd or _find_message_list(hwnd) != list_hwnd:
                return {"success": False, "error": "Requested chat changed during copying."}
            return {"success": True, "raw_text": raw}
        except Exception:
            return {"success": False, "error": "Clipboard or window verification failed; no content returned."}
        finally:
            if opened:
                win32clipboard.CloseClipboard()
