"""Exercise the actual consent callbacks using fake Tk widgets; no window opens."""
import sys
import threading
from unittest.mock import MagicMock

import pytest

from kakao_mcp import approval


@pytest.mark.parametrize("action,checked,expected", [
    ("approve", True, True), ("approve", False, False),
    ("cancel", True, False), ("enter", True, False),
    ("escape", True, False), ("close", True, False), ("timeout", True, False),
    ("cancelled", True, False),
])
def test_only_explicit_checked_approval_grants_consent(monkeypatch, action, checked, expected):
    tk = MagicMock()
    ttk = MagicMock()
    tk.ttk = ttk
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setitem(sys.modules, "tkinter.ttk", ttk)
    root = tk.Tk.return_value
    tk.BooleanVar.return_value.get.return_value = checked
    callbacks = {}
    bindings = {}
    timers = {}
    ttk.Button.side_effect = lambda *args, **kwargs: callbacks.setdefault(kwargs["text"], kwargs["command"]) and MagicMock()
    root.bind.side_effect = lambda key, callback: bindings.update({key: callback})
    root.protocol.side_effect = lambda key, callback: bindings.update({key: callback})
    root.after.side_effect = lambda delay, callback: timers.update({delay: callback})
    event = threading.Event()

    def interact():
        if action == "approve":
            callbacks["이번 1건 전송 승인"]()
        elif action == "cancel":
            callbacks["취소"]()
        elif action in ("enter", "escape"):
            bindings["<Return>" if action == "enter" else "<Escape>"](None)
        elif action == "close":
            bindings["WM_DELETE_WINDOW"]()
        elif action == "timeout":
            timers[approval.APPROVAL_TIMEOUT_SECONDS * 1000]()
        else:
            event.set()
            timers[100]()
    root.mainloop.side_effect = interact
    assert approval.confirm_send("Allowed", "exact\nbody", event) is expected
    tk.Text.return_value.insert.assert_called_once_with("1.0", "exact\nbody")
    root.destroy.assert_called_once()
