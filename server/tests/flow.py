"""Exercise the checkout's MCP server, using only ephemeral logs and in-memory images."""
from contextlib import asynccontextmanager
from tempfile import TemporaryDirectory
import base64
import io
import json
import sys

from mouse_pad import ROOT
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image


@asynccontextmanager
async def tools():
    with TemporaryDirectory(prefix="cu-flow-") as temp:
        spec = StdioServerParameters(command=sys.executable, args=["-B","-u",str(ROOT/"server.py")],
                                     env={"LOCALAPPDATA":temp, "PYTHONUTF8":"1", "PYTHONDONTWRITEBYTECODE":"1"})
        async with stdio_client(spec) as streams, ClientSession(*streams) as client:
            await client.initialize()

            async def call(name, error=None, **args):
                reply = await client.call_tool(name, args)
                value = reply.content[0].text
                if error:
                    assert reply.isError and error.lower() in value.lower(), value[:320]
                    return
                assert not reply.isError, value[:350]
                result = json.loads(value)
                assert "PRIVATE_FIXTURE" not in value and "refresh_error" not in result, value[:350]
                if len(reply.content) == 2:
                    pic = Image.open(io.BytesIO(base64.b64decode(reply.content[1].data)))
                    if "image_region" in result:
                        assert pic.size == tuple(result["image_region"][2:])
                    else:
                        assert pic.size == (result["screenshot"]["img_width"], result["screenshot"]["img_height"])
                    pic.verify()
                    result["_bytes"] = len(reply.content[1].data)
                return result

            yield call
