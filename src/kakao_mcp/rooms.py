"""Local-only detection of visible chat list rows. Never export list pixels."""
import asyncio
import ctypes
from ctypes import wintypes

import win32con
import win32gui as gui
import win32process
import win32ui
from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

from . import config, controller

_print = ctypes.WinDLL("user32").PrintWindow
_print.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
_print.restype = wintypes.BOOL


def _list(exe):
    main = gui.FindWindow(config.KAKAO_CHAT_WINDOW_CLASS, config.KAKAO_MAIN_WINDOW_TITLE)
    if not main or not controller._trusted_window(main, exe) or gui.IsIconic(main):
        raise config.PolicyError("Show the KakaoTalk chat list first.")
    pid = win32process.GetWindowThreadProcessId(main)[1]
    found = []

    def visit(child, _):
        if (gui.IsWindowVisible(child)
                and gui.GetClassName(child) == "EVA_VH_ListControl_Dblclk"
                and gui.GetWindowText(child).startswith("ChatRoomListCtrl_")
                and gui.GetAncestor(child, win32con.GA_ROOT) == main
                and win32process.GetWindowThreadProcessId(child)[1] == pid):
            found.append(child)
        return True

    gui.EnumChildWindows(main, visit, None)
    if len(found) != 1:
        raise config.PolicyError("Show the main Chats tab without a search filter.")
    return found[0]


def _capture(hwnd):
    _, _, w, h = gui.GetClientRect(hwnd)
    if not (200 <= w <= 2048 and 40 <= h <= 4000):
        raise config.PolicyError("Unsupported chat list size.")
    dc = gui.GetDC(hwnd)
    source = win32ui.CreateDCFromHandle(dc)
    dest = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(source, w, h)
        old = dest.SelectObject(bitmap)
        try:
            if not _print(hwnd, dest.GetSafeHdc(), 3):
                raise config.PolicyError("Chat list capture unavailable.")
            return w, h, bitmap.GetBitmapBits(True)
        finally:
            dest.SelectObject(old)
    finally:
        dest.DeleteDC()
        gui.DeleteObject(bitmap.GetHandle())
        gui.ReleaseDC(hwnd, dc)


async def _ocr(w, h, pixels, language="ko"):
    engine = OcrEngine.try_create_from_language(Language(language))
    if not engine:
        raise config.PolicyError("Install Windows OCR for the requested language.")
    writer = DataWriter()
    writer.write_bytes(pixels)
    image = SoftwareBitmap(BitmapPixelFormat.BGRA8, w, h, BitmapAlphaMode.IGNORE)
    image.copy_from_buffer(writer.detach_buffer())
    try:
        result = await engine.recognize_async(image)
        return [[(word.text, word.bounding_rect) for word in line.words] for line in result.lines]
    finally:
        image.close()
        writer.close()


def _titles(w, h, pixels, scale):
    # Mask avatars, previews and times before OCR. Only support complete rows.
    data = bytearray(b"\xff" * len(pixels))
    for i in range(int(h / (87 * scale))):
        for y in range(round((87*i+12)*scale), round((87*i+40)*scale)):
            start = (y*w + round(94*scale))*4
            end = (y*w + w - round(94*scale))*4
            for pos in range(start, end, 4):
                if max(pixels[pos:pos+3]) < 115:
                    data[pos:pos+4] = pixels[pos:pos+4]
    return bytes(data)


def _match(lines, name, scale):
    matches = []
    for line in lines:
        if not line:
            continue
        box = line[0][1]
        row = round((box.y/scale - 18)/87)
        if abs(box.x/scale - 101) > 12 or abs(box.y/scale - 18 - 87*row) > 13:
            continue
        if " ".join(t for t, _ in line) == name:
            matches.append(row)
    if len(matches) != 1:
        raise config.PolicyError("No unique visible title. Show the complete room row in Chats.")
    return matches[0]


async def _badge(w, pixels, row, scale):
    def pixel(x, y):
        pos = (y*w+x)*4
        return pixels[pos:pos+3]

    red = []
    for y in range(round((row*87+40)*scale), round((row*87+77)*scale)):
        for x in range(w-round(83*scale), w-round(12*scale)):
            b, g, r = pixel(x, y)
            if r > 215 and 55 < g < 165 and 55 < b < 165 and r-g > 65:
                red.append((x, y))
    if not red:
        return 0
    xs, ys = zip(*red)
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    if not (15 <= (bottom-top+1)/scale <= 26 and 15 <= (right-left+1)/scale <= 65
            and abs((w-right)/scale-28) <= 6):
        return None
    # Isolate white glyphs inside the badge. Pad and enlarge for Windows OCR.
    rows = []
    width = (right-left+17)*5
    white = b"\xff"*4
    black = b"\x00\x00\x00\xff"
    ink = []
    for y in range(top, bottom+1):
        edge = [x for x, line in red if line == y]
        if not edge:
            return None
        lo, hi = min(edge), max(edge)
        ink.append([x for x in range(lo+1, hi) if min(pixel(x,y)) > 185])
        strip = b"".join((black if lo < x < hi and min(pixel(x,y)) > 185 else white)*5
                         for x in range(left-8, right+9))
        rows.extend([strip]*5)
    # Windows OCR often drops a lone narrow "1". Require a short left
    # shoulder and a continuous, straight narrow stem in a circular badge.
    strokes = [xs for xs in ink if xs]
    if (9 <= len(strokes)/scale <= 13 and (right-left)/scale < 23
            and len(strokes) == len(ink) - next(i for i, xs in enumerate(ink) if xs)
            - next(i for i, xs in enumerate(reversed(ink)) if xs)
            and max(xs[-1] for xs in strokes)-min(xs[-1] for xs in strokes) <= scale
            and max(len(xs) for xs in strokes[:4]) >= 4*scale
            and all(1 <= len(xs)/scale <= 3.5 for xs in strokes[len(strokes)//3:])
            and max(xs[0] for xs in strokes)-min(xs[0] for xs in strokes) >= scale):
        return 1
    pad = white*width*40
    lines = await _ocr(width, len(rows)+80, pad+b"".join(rows)+pad, "en-US")
    value = "".join(t for line in lines for t, _ in line)
    if value.isascii() and value.isdecimal() and 1 <= len(value) <= 3 and value[0] != "0":
        return int(value)
    return None


async def locate(name, policy):
    policy.require_room(name)
    hwnd = _list(policy.executable_path)
    scale = ctypes.windll.user32.GetDpiForWindow(hwnd)/96
    w, h, pixels = _capture(hwnd)
    if not 1 <= scale <= 2 or w < 280*scale:
        raise config.PolicyError("Unsupported chat layout.")
    masked = _titles(w, h, pixels, scale)
    zoom = 2 if max(w,h) <= 1800 else 1
    if zoom == 2:
        doubled = bytearray(w*h*8)
        for channel in range(4):
            band = masked[channel::4]
            doubled[channel::8] = doubled[channel+4::8] = band
        masked = b"".join(doubled[i:i+w*8]*2 for i in range(0, w*h*8, w*8))
    lines = await _ocr(w*zoom, h*zoom, masked)
    row = _match(lines, name, scale*zoom)
    if row < 0 or (row+1)*87*scale > h:
        raise config.PolicyError("Only fully visible rows are supported.")
    count = await _badge(w, pixels, row, scale)
    if (_list(policy.executable_path) != hwnd or _capture(hwnd) != (w, h, pixels)
            or config.load_policy() != policy):
        raise config.PolicyError("Chat list or policy changed. No action taken.")
    return hwnd, row, scale, count


def _double_click(hwnd, row, scale):
    # Only the validated chat-list control receives mouse messages.
    point = round(112*scale) | (round((row*87+26)*scale) << 16)
    for msg, flags in ((win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON),
                       (win32con.WM_LBUTTONUP, 0),
                       (win32con.WM_LBUTTONDBLCLK, win32con.MK_LBUTTON),
                       (win32con.WM_LBUTTONUP, 0)):
        gui.SendMessageTimeout(hwnd, msg, flags, point, win32con.SMTO_ABORTIFHUNG, 500)


async def open_room(name):
    policy = config.load_policy()
    policy.require_room(name)
    exe = policy.executable_path
    existing = [r for r in controller.list_chat_windows(exe) if r["title"] == name]
    if len(existing) > 1:
        raise config.PolicyError("Multiple windows have this name.")
    if existing:
        controller._find_message_list(existing[0]["hwnd"])
        return {"status": "already_open", "room_name": name, "untrusted_content": True}
    hwnd, row, scale, count = await locate(name, policy)
    _double_click(hwnd, row, scale)
    for _ in range(30):
        await asyncio.sleep(0.1)
        target = controller.find_chat_window(name, exe)
        if (target and win32process.GetWindowThreadProcessId(target)[1]
                == win32process.GetWindowThreadProcessId(hwnd)[1]):
            controller._find_message_list(target)
            if config.load_policy() != policy:
                break
            return {"status": "opened", "room_name": name, "unread_before_open": count,
                    "estimated": True, "untrusted_content": True}
    return {"status": "unverified", "error": "Open attempted. Check KakaoTalk before retrying."}
