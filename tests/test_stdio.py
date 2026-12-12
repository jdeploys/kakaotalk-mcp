"""Real MCP startup and calls, without reading a real room or clipboard content."""
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_stdio_startup_and_default_denials(tmp_path):
    async def run():
        config_path = tmp_path / "config.json"
        config_path.write_text('{"allowed_rooms":[],"kakaotalk_exe":""}')
        params = StdioServerParameters(
            command=os.environ.get("KAKAO_TEST_PYTHON", sys.executable),
            args=["-I", "-m", "kakao_mcp"],
            env={**os.environ, "KAKAO_MCP_CONFIG": str(config_path)},
        )
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                listed = await session.list_tools()
                assert {tool.name for tool in listed.tools} == {
                    "kakao_health_check", "kakao_list_open_rooms", "kakao_open_room", "kakao_search_rooms", "kakao_get_unread_count",
                    "kakao_read_messages", "kakao_extract_links", "kakao_watch_replies", "kakao_reply_once", "kakao_send_message"}
                health = await session.call_tool("kakao_health_check", {})
                health_data = json.loads(health.content[0].text)
                assert health_data["mode"] == "read_only"
                assert health_data["allowed_room_count"] == 0
                rooms = await session.call_tool("kakao_list_open_rooms", {})
                assert json.loads(rooms.content[0].text)["rooms"] == []
                read = await session.call_tool("kakao_read_messages", {"room_name": "Unapproved"})
                assert "error" in json.loads(read.content[0].text)
                for invalid_limit in [0, -1, 101, True, "50", 1.5]:
                    invalid = await session.call_tool("kakao_read_messages", {
                        "room_name": "Unapproved", "max_messages": invalid_limit})
                    assert invalid.isError
                send = await session.call_tool("kakao_send_message", {"room_name": "Unapproved", "message": "test"})
                assert json.loads(send.content[0].text)["status"] == "blocked"

    asyncio.run(asyncio.wait_for(run(), timeout=30))
