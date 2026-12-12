"""Local, fail-closed policy. No tool can edit or expand this policy."""
import json
import os
from dataclasses import dataclass
from pathlib import Path

MAX_MESSAGES = 100
MAX_RAW_CHARS = 256_000
MAX_RESPONSE_CHARS = 24_000
MAX_CONFIG_BYTES = 16_384
KAKAO_CHAT_WINDOW_CLASS = "EVA_Window_Dblclk"
KAKAO_MAIN_WINDOW_TITLE = "카카오톡"


class PolicyError(ValueError):
    """Safe-to-display policy rejection."""


@dataclass(frozen=True)
class Policy:
    allowed_rooms: frozenset[str] = frozenset()
    executable_path: str = ""
    send_enabled: bool = False
    reply_sender: str = ""
    reply_until: int = 0
    reply_room: str = ""

    def require_room(self, room_name: str) -> None:
        if not isinstance(room_name, str) or room_name not in self.allowed_rooms:
            raise PolicyError("Room is not allowed by the local configuration.")


def _local_absolute_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise ValueError("Expected an absolute local path")
    resolved = path.resolve(strict=True)
    if str(resolved).startswith(("\\\\", "//")) or not resolved.is_file():
        raise ValueError("Expected a local file")
    return resolved


def load_policy() -> Policy:
    """Reload on each operation so removals take effect without a restart."""
    config_path = os.environ.get("KAKAO_MCP_CONFIG")
    if not config_path:
        return Policy()
    try:
        path = _local_absolute_path(config_path)
        with path.open("rb") as stream:
            raw = stream.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES:
            raise ValueError("Config too large")
        data = json.loads(raw.decode("utf-8-sig"))
        required = {"allowed_rooms", "kakaotalk_exe"}
        if (not isinstance(data, dict) or not required <= set(data)
                or set(data) - required - {"send_enabled", "reply_to"}):
            raise ValueError("Unknown or missing config keys")
        send_enabled = data.get("send_enabled", False)
        if type(send_enabled) is not bool:
            raise ValueError("send_enabled must be a boolean")
        rooms = data["allowed_rooms"]
        if not isinstance(rooms, list) or len(rooms) > 20:
            raise ValueError("Invalid room list")
        for room in rooms:
            if (not isinstance(room, str) or not room.strip() or len(room) > 200
                    or any(ord(char) < 32 for char in room) or room == "*"):
                raise ValueError("Invalid room name")
        if len(set(rooms)) != len(rooms):
            raise ValueError("Duplicate room names")
        executable = data["kakaotalk_exe"]
        if not isinstance(executable, str):
            raise ValueError("Invalid executable")
        if not executable and not rooms:
            return Policy()
        exe = _local_absolute_path(executable)
        if exe.name.casefold() != "kakaotalk.exe":
            raise ValueError("Unexpected executable")
        if "reply_to" in data:
            rule = data["reply_to"]
            if (not send_enabled or not isinstance(rule, dict)
                    or set(rule) not in ({"room", "sender"}, {"room", "sender", "until"})
                    or rule["room"] not in rooms
                    or not isinstance(rule["sender"], str) or not rule["sender"].strip()
                    or len(rule["sender"]) > 100 or rule["sender"] == "*"
                    or not rule["sender"].isprintable() or type(rule.get("until", 0)) is not int):
                raise ValueError("Invalid scoped reply policy")
            return Policy(frozenset(rooms), str(exe), True, rule["sender"],
                          rule.get("until", 2**63 - 1), rule["room"])
        return Policy(frozenset(rooms), str(exe), send_enabled)
    except (ValueError, OSError, RuntimeError, TypeError) as exc:
        raise PolicyError("Invalid local policy; access denied. Check SECURITY.md.") from exc


def validate_limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= MAX_MESSAGES:
        raise PolicyError(f"max_messages must be an integer from 1 to {MAX_MESSAGES}.")
    return value
