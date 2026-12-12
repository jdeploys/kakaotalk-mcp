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
