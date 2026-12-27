import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from portlatch import LEGACY, MODERN, Client, ClientError, Server, ToolError
from portlatch.cli import main
from portlatch.client import review

EXAMPLE = [sys.executable, str(Path(__file__).parent.parent / "examples" / "timetable.py")]
META = {"_meta": {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}}


def make() -> Server:
    server = Server("t")

    @server.tool(read_only=True)
    def double(number: int) -> dict:
        """Double a number."""
        if number < 0:
            raise ToolError("use a positive number")
        if number == 13:
            raise RuntimeError("password=hunter2")
        return {"value": number * 2}

    return server


def ask(server, method, params=None, id=1):
    return server.handle({"jsonrpc": "2.0", "id": id, "method": method, "params": META | (params or {})})


class Modern(unittest.TestCase):
    def test_discover_and_list_need_no_handshake(self):
        found = ask(make(), "server/discover")["result"]
        self.assertEqual((found["supportedVersions"], found["resultType"]), ([MODERN], "complete"))
        self.assertEqual(found["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "t")
        listed = ask(make(), "tools/list")["result"]
        self.assertEqual(listed["tools"][0]["inputSchema"]["required"], ["number"])
        self.assertTrue({"ttlMs", "cacheScope"} <= listed.keys())

    def test_calls(self):
        def call(arguments, name="double"):
            return ask(make(), "tools/call", {"name": name, "arguments": arguments})

        self.assertEqual(call({"number": 4})["result"]["structuredContent"], {"value": 8})
        for arguments, message in (({"number": "4"}, "must be of type integer"), ({}, "number is required"),
                                   ({"number": True}, "integer"), ({"number": 1, "x": 1}, "x is not a known"),
                                   ({"number": -1}, "use a positive number")):
            result = call(arguments)["result"]
            self.assertTrue(result["isError"])
            self.assertIn(message, result["content"][0]["text"])
        self.assertEqual(call({}, "nope")["error"]["code"], -32602)

    def test_internal_errors_do_not_leak(self):
        with contextlib.redirect_stderr(io.StringIO()) as log:
            text = json.dumps(ask(make(), "tools/call", {"name": "double", "arguments": {"number": 13}}))
        self.assertNotIn("hunter2", text)
        self.assertIn("hunter2", log.getvalue())

    def test_protocol_errors(self):
        other = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2030-01-01"}}
        error = ask(make(), "tools/list", other)["error"]
        self.assertEqual((error["code"], error["data"]["supported"]), (-32022, [MODERN]))
        half = {"_meta": {"io.modelcontextprotocol/protocolVersion": MODERN}}
        self.assertEqual(ask(make(), "tools/list", half)["error"]["code"], -32602)
        self.assertEqual(ask(make(), "tools/list", {"_meta": {}})["error"]["code"], -32602)
        self.assertEqual(ask(make(), "nope")["error"]["code"], -32601)
        self.assertEqual(make().handle([])["error"]["code"], -32600)


class Legacy(unittest.TestCase):
    def test_handshake_picks_a_version_both_know(self):
        for wanted, agreed in ((LEGACY[2], LEGACY[2]), ("1999-01-01", LEGACY[0])):
            server = make()
            hello = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {"protocolVersion": wanted}})
            self.assertEqual(hello["result"]["protocolVersion"], agreed)
            self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
            listed = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            self.assertEqual(len(listed["result"]["tools"]), 1)


class Stream(unittest.TestCase):
    def talk(self, server, *messages):
        out = io.StringIO()
        server.run(iter([m if isinstance(m, str) else json.dumps({"jsonrpc": "2.0", **m}) for m in messages]), out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_slow_calls_do_not_block_and_prints_stay_out(self):
        server = Server("t")

        @server.tool
        def wait(seconds: float) -> str:
            print("noise")
            time.sleep(seconds)
            return "done"

        def call(id, seconds):
            return {"id": id, "method": "tools/call", "params": META | {"name": "wait", "arguments": {"seconds": seconds}}}

        with contextlib.redirect_stderr(io.StringIO()):
            answers = self.talk(server, "{bad", call(1, 0.2), call(2, 0.0), call(3, 0.2),
                                {"method": "notifications/cancelled", "params": {"requestId": 3}})
        self.assertEqual(answers[0]["error"]["code"], -32700)
        self.assertEqual([a["id"] for a in answers[1:]], [2, 1])


class Clients(unittest.TestCase):
    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(list(args))
        return code, out.getvalue()

    def test_example_server(self):
        code, text = self.cli("inspect", "--", *EXAMPLE)
        self.assertEqual(code, 0)
        self.assertIn(f"protocol {MODERN} (stateless)", text)
        self.assertIn("find_trains(origin, destination, [after])", text)
        self.assertEqual(self.cli("inspect", "--strict", "--", *EXAMPLE)[0], 1)
        code, text = self.cli("call", "find_trains", '{"origin": "Lyon", "destination": "Rome"}', "--", *EXAMPLE)
        self.assertEqual(code, 1)
        self.assertIn("Known cities", text)

    def test_falls_back_to_the_old_handshake(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "old.py")
            path.write_text(
                "import json, sys\nprint('Starting up...', flush=True)\nfor line in sys.stdin:\n"
                "    m = json.loads(line)\n    if 'id' not in m: continue\n"
                "    r = {'initialize': {'protocolVersion': '2025-06-18', 'capabilities': {}, "
                "'serverInfo': {'name': 'old'}}, 'tools/list': {'tools': ["
                "{'name': 'x', 'inputSchema': {'type': 'object'}}]}}.get(m['method'])\n"
                "    e = {'result': r} if r else {'error': {'code': -32601, 'message': 'no'}}\n"
                "    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], **e}), flush=True)\n")
            with Client([sys.executable, str(path)]) as client:
                self.assertEqual((client.version, client.server["name"]), ("2025-06-18", "old"))
                notes = " ".join(review(client.tools(), client.noise))
        for part in ("Starting up", "description", "readOnlyHint"):
            self.assertIn(part, notes)

    def test_dead_server(self):
        with self.assertRaises(ClientError), Client([sys.executable, "-c", "pass"]):
            pass
        self.assertEqual(self.cli("inspect", "--", "/no/such/command")[0], 2)


if __name__ == "__main__":
    unittest.main()
