"""One local approval per bounded text submission; never retries a send."""
import ctypes
import hashlib
import os
from pathlib import Path
from ctypes import wintypes
from dataclasses import dataclass
import threading
import time
import unicodedata

import win32con
import win32gui
import win32process

from . import approval, config, controller, parser

MAX_TEXT_CHARS = 2000
MIN_PROMPT_INTERVAL = 10
_send_lock = threading.Lock()
_last_prompt = float("-inf")
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_send_message = _user32.SendMessageTimeoutW
_send_message.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t,
                          ctypes.c_ssize_t, wintypes.UINT, wintypes.UINT,
                          ctypes.POINTER(ctypes.c_size_t)]
_send_message.restype = ctypes.c_ssize_t


@dataclass(frozen=True)
class Target:
    room: str
    executable: str
    hwnd: int
    edit: int
    pid: int


def _validate_text(room: str, message: str) -> None:
    if not isinstance(room, str) or not room or len(room) > 200:
        raise config.PolicyError("Invalid room name.")
    if not isinstance(message, str) or not message.strip() or len(message) > MAX_TEXT_CHARS:
        raise config.PolicyError("Message must contain 1..2000 characters.")
    # Prevent invisible controls or bidirectional overrides from obscuring consent.
    for value, newline_allowed in ((room, False), (message, True)):
        if any(unicodedata.category(char).startswith("C")
               and not (char == "\n" and newline_allowed) for char in value):
            raise config.PolicyError("Control or invisible characters are not supported.")


def _policy(room: str) -> config.Policy:
    policy = config.load_policy()
    policy.require_room(room)
    if not policy.send_enabled:
        raise config.PolicyError("Text sending is disabled in the local configuration.")
    return policy


def _resolve_target(room: str, executable: str) -> Target:
    hwnd = controller.find_chat_window(room, executable)
    if hwnd is None:
        raise config.PolicyError("Open exactly one allowed chat room before requesting a send.")
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    edits = []

    def visit(child, _):
        if (win32gui.GetClassName(child).casefold() == "richedit50w"
                and win32gui.IsWindowVisible(child) and win32gui.IsWindowEnabled(child)):
            _, child_pid = win32process.GetWindowThreadProcessId(child)
            if child_pid == pid and win32gui.GetAncestor(child, win32con.GA_ROOT) == hwnd:
                edits.append(child)
        return True

    win32gui.EnumChildWindows(hwnd, visit, None)
    if len(edits) != 1:
        raise config.PolicyError("A unique, enabled chat input could not be verified.")
    return Target(room, executable, hwnd, edits[0], pid)


def _message(hwnd: int, msg: int, wparam: int = 0, lparam: int = 0) -> int:
    result = ctypes.c_size_t()
    # Bounded synchronous messages to one HWND, never global keyboard input.
    ok = _send_message(hwnd, msg, wparam, lparam,
                       win32con.SMTO_ABORTIFHUNG | win32con.SMTO_BLOCK, 1000,
                       ctypes.byref(result))
    if not ok:
        raise OSError("Target did not acknowledge the window message")
    return result.value


def _input_text(edit: int) -> str:
    length = _message(edit, win32con.WM_GETTEXTLENGTH)
    if length > MAX_TEXT_CHARS * 2:
        raise config.PolicyError("Existing input is too large; leave it untouched.")
    buffer = ctypes.create_unicode_buffer(MAX_TEXT_CHARS * 2 + 1)
    copied = _message(edit, win32con.WM_GETTEXT, len(buffer), ctypes.addressof(buffer))
    if copied >= len(buffer) - 1:
        raise config.PolicyError("Input changed or exceeds the supported size.")
    return buffer.value


def _same_text(actual: str, expected: str) -> bool:
    # RichEdit may normalize LF to CRLF; do not change the approved body otherwise.
    return actual.replace("\r\n", "\n") == expected


def _dispatch(target: Target, message: str, reauthorize, expected_input: str = "") -> dict:
    touched = False
    attempted = False
    try:
        with controller._lock:
            reauthorize()
            if _input_text(target.edit) != expected_input:
                return {"status": "blocked", "error": "Existing draft was left untouched."}
            buffer = ctypes.create_unicode_buffer(message)
            touched = True
            _message(target.edit, win32con.WM_SETTEXT, 0, ctypes.addressof(buffer))
            if not _same_text(_input_text(target.edit), message):
                return {"status": "draft_only", "error": "Input does not match approved text. Inspect the draft; no send key issued."}
            reauthorize()
            # Recheck after identity/policy validation, immediately before Enter.
            if not _same_text(_input_text(target.edit), message):
                return {"status": "draft_only", "error": "Draft changed. No send key issued."}
            attempted = True
            # Queue keys to the specific input HWND so KakaoTalk's message loop
            # can handle its send shortcut. Direct SendMessage bypasses that loop.
            # No asynchronous message contains a pointer or changes global focus.
            win32gui.PostMessage(target.edit, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0x001C0001)
            win32gui.PostMessage(target.edit, win32con.WM_KEYUP, win32con.VK_RETURN, 0xC01C0001)
            return {"status": "submission_attempted",
                    "delivery_confirmed": False,
                    "message": "Submission queued once. Check KakaoTalk; do not automatically retry."}
    except Exception:
        return {"status": "delivery_unknown" if attempted else "draft_only" if touched else "blocked",
                "delivery_confirmed": False,
                "error": "Operation stopped. Inspect KakaoTalk; do not automatically retry or clear the draft."}


def context_id(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def reply_once(room: str, message: str, context: str, cancelled: threading.Event) -> dict:
    """One locally delegated response to a specific, unchanged chat snapshot."""
    if not _send_lock.acquire(blocking=False):
        return {"status": "blocked", "error": "Send in progress."}
    try:
        _validate_text(room, message)
        policy = _policy(room)
        if not policy.reply_sender or time.time() >= policy.reply_until:
            raise config.PolicyError("No active reply delegation.")
        target = _resolve_target(room, policy.executable_path)

        def verify():
            if (cancelled.is_set() or time.time() >= policy.reply_until
                    or _policy(room) != policy or _resolve_target(room, policy.executable_path) != target):
                raise config.PolicyError("Reply scope changed or expired.")
            result = controller.read_chat_messages(room, policy.executable_path)
            if not result["success"] or context_id(result["raw_text"]) != context:
                raise config.PolicyError("Conversation changed or unavailable.")
            chat = parser.parse_chat_text(result["raw_text"])
            if (chat["room_name"] not in (None, room) or not chat["messages"]
                    or chat["messages"][-1]["sender"] != policy.reply_sender):
                raise config.PolicyError("Last sender is outside the reply scope.")
            if cancelled.is_set() or time.time() >= policy.reply_until or _policy(room) != policy:
                raise config.PolicyError("Reply cancelled or expired.")

        verify()
        initial = _input_text(target.edit)
        if initial not in ("", "메시지 입력"):
            raise config.PolicyError("Existing draft was left untouched.")
        # Atomic reservation spans MCP processes, including restarts. Never retry.
        directory = Path(os.environ["KAKAO_MCP_CONFIG"]).resolve().parent / "reply-receipts"
        directory.mkdir(exist_ok=True)
        (directory / context).touch(exist_ok=False)
        outcome = _dispatch(target, message, verify, initial)
        if outcome["status"] == "submission_attempted":
            try:
                time.sleep(0.5)
                if (_resolve_target(room, policy.executable_path) == target
                        and _same_text(_input_text(target.edit), message)):
                    return {"status": "draft_remaining", "delivery_confirmed": False,
                            "error": "Text remains in the editor. Check history; do not retry."}
            except Exception:
                return {"status": "delivery_unknown", "delivery_confirmed": False}
        return outcome
    except config.PolicyError as exc:
        return {"status": "blocked", "error": str(exc)}
    except FileExistsError:
        return {"status": "blocked", "error": "This conversation was already claimed."}
    except Exception:
        return {"status": "blocked", "error": "Unable to verify the reply scope."}
    finally:
        _send_lock.release()


def send_text(room: str, message: str, cancelled: threading.Event) -> dict:
    global _last_prompt
    if not _send_lock.acquire(blocking=False):
        return {"status": "blocked", "error": "Another approval or send is already in progress."}
    try:
        _validate_text(room, message)
        policy = _policy(room)
        target = _resolve_target(room, policy.executable_path)
        if cancelled.is_set():
            return {"status": "cancelled"}
        initial = _input_text(target.edit)
        if initial not in ("", "메시지 입력"):
            return {"status": "blocked", "error": "Existing draft was left untouched."}
        started = time.monotonic()
        if started - _last_prompt < MIN_PROMPT_INTERVAL:
            return {"status": "blocked", "error": "Approval requests are limited to one per 10 seconds."}
        _last_prompt = started
        options = {"replace_prompt": True} if initial else {}
        if not approval.confirm_send(room, message, cancelled, **options):
            return {"status": "cancelled", "message": "No text was inserted or sent."}

        def reauthorize():
            if cancelled.is_set() or time.monotonic() - started >= approval.APPROVAL_TIMEOUT_SECONDS:
                raise config.PolicyError("Approval was cancelled or expired.")
            current = _policy(room)
            if current.executable_path != target.executable:
                raise config.PolicyError("Configured executable changed.")
            if _resolve_target(room, current.executable_path) != target:
                raise config.PolicyError("Chat window changed after approval.")

        reauthorize()
        return _dispatch(target, message, reauthorize, initial)
    except config.PolicyError as exc:
        return {"status": "blocked", "error": str(exc)}
    except Exception:
        return {"status": "blocked", "error": "Unable to obtain local approval or verify the target. No send attempted."}
    finally:
        _send_lock.release()
