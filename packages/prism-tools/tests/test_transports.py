import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from mcp import ClientSession, StdioServerParameters, stdio_client
except ImportError:
    ClientSession = None


class CliTests(unittest.TestCase):
    def test_file_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "local.txt"
            path.write_bytes(b"abc")
            cmd = [sys.executable, "-m", "prism_tools.cli", "--run", "file.checksum", "--args", '{"path":"doc"}']
            missing = subprocess.run(cmd, capture_output=True)
            self.assertNotEqual(missing.returncode, 0)
            result = subprocess.check_output([*cmd, "--input", f"doc={path}"])
            self.assertEqual(json.loads(result)["bytes"], 3)


@unittest.skipUnless(ClientSession, "requires mcp")
class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        for extra in ([], ["--allow", "file.checksum"]):
            params = StdioServerParameters(command=sys.executable, args=["-m", "prism_tools.server", *extra])
            async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
                await session.initialize()
                tools = await session.list_tools()
                self.assertEqual(len(tools.tools), 2 + bool(extra))
                response = await session.call_tool("describe_tool", {"name": "file.checksum"})
                self.assertEqual(json.loads(response.content[0].text)["enabled"], bool(extra))
                if extra:
                    payload = {
                        "name": "file.checksum",
                        "arguments": {"path": "a"},
                        "files": {"a": base64.b64encode(b"abc").decode()},
                    }
                    output = await session.call_tool("execute_tool", payload)
                    self.assertEqual(json.loads(output.content[0].text)["bytes"], 3)
                    payload["name"] = "file.compare"
                    self.assertTrue((await session.call_tool("execute_tool", payload)).is_error)
