"""Small stdio client for a scheduler without a hot-reloaded MCP connection."""
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from . import config


async def run():
    _, path, room, speaker, action = sys.argv
    os.environ["KAKAO_MCP_CONFIG"] = path
    policy = config.load_policy()
    if (room, speaker) != (policy.reply_room, policy.reply_sender):
        raise SystemExit("Watch policy mismatch.")
    if action == "poll":
        name = "kakao_watch_replies"
        args = {"room_name": room, "speaker": speaker}
    elif action == "reply":
        request = json.loads(sys.stdin.buffer.read(16384).decode("utf-8-sig"))
        name = "kakao_reply_once"
        args = {"room_name": room, "context_id": request["context_id"], "message": request["message"]}
    else:
        raise SystemExit("Expected poll or reply.")
    params = StdioServerParameters(command=sys.executable, args=["-I", "-m", "kakao_mcp"],
                                   env={"KAKAO_MCP_CONFIG": path})
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            response = await session.call_tool(name, args)
            if response.isError:
                raise SystemExit("MCP request failed.")
            print(response.content[0].text)


if __name__ == "__main__":
    asyncio.run(run())
