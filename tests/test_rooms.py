import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from kakao_mcp import rooms, config, server


def test_title_must_be_unique_and_complete():
    line = [("Test", SimpleNamespace(x=101, y=18))]
    assert rooms._match([line], "Test", 1) == 0
    for lines in ([line, line], [line + [("2", None)]], []):
        with pytest.raises(config.PolicyError):
            rooms._match(lines, "Test", 1)


def test_badge_missing_unreadable_and_one():
    pixels = bytearray(b"\xff"*4*400*87)
    def read():
        return asyncio.run(rooms._badge(400, pixels, 0, 1))

    assert read() == 0
    for y in range(48, 69):
        for x in range(352, 373):
            if (x-362)**2 + (y-58)**2 <= 100:
                pos = (y*400+x)*4
                pixels[pos:pos+3] = bytes([105, 120, 252])
    with patch.object(rooms, "_ocr", return_value=[]):
        assert read() is None
    with patch.object(rooms, "_ocr", return_value=[[("23", None)]]):
        assert read() == 23
    for y in range(52, 63):
        for x in range(359 if y < 55 else 361, 364):
            pos = (y*400+x)*4
            pixels[pos:pos+3] = b"\xff"*3
    assert read() == 1


def test_denied_badge_never_captures():
    with patch.object(config, "load_policy", return_value=config.Policy()), patch.object(rooms, "_capture") as cap:
        assert asyncio.run(server.kakao_get_unread_count("Other"))["unread_count"] is None
        cap.assert_not_called()


def test_open_denies_unlisted_before_listing():
    with patch.object(config, "load_policy", return_value=config.Policy()), patch.object(rooms, "_list") as view:
        assert "error" in asyncio.run(server.kakao_open_room("Private"))
        view.assert_not_called()


@pytest.mark.parametrize("existing", [1, 2])
def test_never_click_existing_or_ambiguous(existing):
    policy = config.Policy(frozenset({"Test"}), "exe")
    with (patch.object(config, "load_policy", return_value=policy),
          patch.object(rooms.controller, "list_chat_windows", return_value=[{"title":"Test", "hwnd":1}]*existing),
          patch.object(rooms.controller, "_find_message_list"),
          patch.object(rooms, "_double_click") as click):
        result = asyncio.run(server.kakao_open_room("Test"))
        assert (result.get("status") == "already_open") == (existing == 1)
        click.assert_not_called()


def test_open_checks_result_and_retains_pre_open_count():
    policy = config.Policy(frozenset({"Test"}), "exe")
    with (patch.object(config, "load_policy", return_value=policy),
          patch.object(rooms.controller, "list_chat_windows", return_value=[]),
          patch.object(rooms, "locate", return_value=(12, 1, 1, 5)),
          patch.object(rooms.gui, "SendMessageTimeout") as send,
          patch.object(rooms.controller, "find_chat_window", return_value=13),
          patch.object(rooms.win32process, "GetWindowThreadProcessId", return_value=(1, 2)),
          patch.object(rooms.controller, "_find_message_list") as verify):
        result = asyncio.run(server.kakao_open_room("Test"))
        assert result["status"] == "opened" and result["unread_before_open"] == 5
        verify.assert_called_once_with(13)
        assert len(send.call_args_list) == 4
        assert all(call.args[0] == 12 for call in send.call_args_list)


def test_native_list_receives_double_click_on_second_row():
    """Use an invisible fixture window, never the user's KakaoTalk."""
    import win32api
    import win32con
    import win32gui

    received = []

    def procedure(hwnd, msg, wp, lp):
        if msg == win32con.WM_LBUTTONDBLCLK:
            received.append((hwnd, lp & 65535, lp >> 16))
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wp, lp)

    cls = win32gui.WNDCLASS()
    cls.hInstance = win32api.GetModuleHandle(None)
    cls.lpszClassName = "KakaoMcpTestList"
    cls.lpfnWndProc = procedure
    atom = win32gui.RegisterClass(cls)
    try:
        hwnd = win32gui.CreateWindow(atom, "", 0, 0, 0, 400, 500, 0, 0, cls.hInstance, None)
        try:
            rooms._double_click(hwnd, 1, 1)
            assert received == [(hwnd, 112, 113)]
        finally:
            win32gui.DestroyWindow(hwnd)
    finally:
        win32gui.UnregisterClass(atom, cls.hInstance)
