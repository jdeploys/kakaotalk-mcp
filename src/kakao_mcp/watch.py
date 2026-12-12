"""Poll the configured conversation. Persist digests, never chat text."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from . import config, controller, rooms, sender


def _frame(hwnd):
    try:
        _, _, pixels = rooms._capture(controller._find_message_list(hwnd))
        return hashlib.sha256(pixels).hexdigest()
    except Exception:
        return None


def _save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(data).encode())
    os.replace(stream.name, path)


def poll(room, speaker, read):
    policy = sender._policy(room)
    if speaker != policy.reply_sender or not speaker or time.time() >= policy.reply_until:
        raise config.PolicyError("No active watch for this sender.")
    key = sender.context_id(json.dumps([room, speaker, policy.executable_path]))
    path = Path(os.environ["KAKAO_MCP_CONFIG"]).resolve().parent / ("watch-" + key + ".json")
    with controller._lock:
        hwnd = controller.find_chat_window(room, policy.executable_path)
        if not hwnd:
            return {"status": "room_unavailable"}
        old = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
        frame = _frame(hwnd)
        now = time.time()
        if frame and old.get("frame") == frame and 0 <= now-old["checked"] < 300:
            return {"status": "unchanged"}
        result = read(room, 15)
        if "error" in result or config.load_policy() != policy:
            return {"status": "unavailable"}
        messages = result["messages"]
        ids = [sender.context_id(json.dumps([m["sender"], m["time"], m["text"].split("\n")[0]]))
               for m in messages]
        previous = old.get("tail", [])
        # Match the longest overlapping suffix, tolerating older history loading.
        overlap = next((n for n in range(min(len(previous), len(ids)), 0, -1)
                        if previous[-n:] == ids[:n]), 0)
        _save(path, {"tail": ids, "checked": now, "frame": frame})
        if not previous:
            return {"status": "initialized"}
        if previous[-1] == ids[-1] or overlap == len(ids):
            return {"status": "unchanged"}
        if not overlap and previous[-1] not in ids:
            return {"status": "resynced"}
        if messages[-1]["sender"] != speaker:
            return {"status": "other_sender"}
        if (path.parent / "reply-receipts" / result["context_id"]).exists():
            return {"status": "already_claimed"}
        return {"status": "new_reply", **result}
