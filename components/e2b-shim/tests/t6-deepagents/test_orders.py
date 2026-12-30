# Copyright 2026 The OpenSandbox Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Offline checks. The unmodified client talks to an in-process HTTP fixture."""

import gzip
import io
import json
import os
import struct
import subprocess
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import orders

CREATE = "POST /compat/e2b/v2/sandboxes"
DELETE = "DELETE /compat/e2b/sandboxes/opaque-id-17"
STAT = "POST /filesystem.Filesystem/Stat"
WRITE = "POST /files"
COMMAND = "POST /process.Process/Start"
READ = "GET /files"
EXPECTED = [CREATE, STAT, WRITE, COMMAND, STAT, READ, DELETE]


def frame(item: dict, flags: int = 0) -> bytes:
    """Encode one Connect streaming envelope."""
    data = json.dumps(item).encode()
    return struct.pack(">BI", flags, len(data)) + data


class RecorderServer(ThreadingHTTPServer):
    case: "OrdersTest"


class Recorder(BaseHTTPRequestHandler):
    """Respond only to the seven calls of this workflow. No commands run here."""

    def log_message(self, format: str, *args: object) -> None:
        pass

    def send(
        self, status: int, payload: object, media: str = "application/json"
    ) -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        if status == 503:
            self.send_header("Should-Retry", "true")
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self) -> None:
        url = urlsplit(self.path)
        route = f"{self.command} {url.path}"
        if self.headers.get("Transfer-Encoding") == "chunked":
            chunks = []
            while size := int(self.rfile.readline().split(b";")[0], 16):
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)
            self.rfile.readline()
            body = b"".join(chunks)
        else:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        assert isinstance(self.server, RecorderServer)
        test = self.server.case
        test.calls.append(route)
        test.versions.append(self.request_version)
        if route in (CREATE, DELETE):
            auth_ok = self.headers.get("x-api-key") == "public-fixture" and (
                "x-access-token" not in self.headers
                and "idempotency-key" not in self.headers
            )
        else:
            auth_ok = (
                self.headers.get("x-access-token") == "fixture-token"
                and self.headers.get("e2b-sandbox-id") == "opaque-id-17"
                and self.headers.get("e2b-sandbox-port") == "49983"
                and "x-api-key" not in self.headers
            )
        test.auth.append(auth_ok)
        if (route, test.fault) in {(CREATE, "lost_create"), (DELETE, "lost_delete")}:
            # Read the full mutation, then lose its reply.
            self.close_connection = True
            return
        if route == CREATE:
            test.creation = json.loads(body)
            if test.fault == "create":
                return self.send(
                    503, {"code": 503, "message": "sensitive-server-detail"}
                )
            return self.send(
                201,
                {
                    "templateID": "base",
                    "clientID": "local",
                    "sandboxID": "opaque-id-17",
                    "envdVersion": "0.8.0",
                    "envdAccessToken": "fixture-token",
                    "domain": "fixture.invalid",
                },
            )
        if route == DELETE:
            if test.fault == "double":
                return self.send(
                    503, {"code": 503, "message": "sensitive-server-detail"}
                )
            if test.fault == "delete":
                return self.send(404, {"code": 404, "message": "missing"})
            return self.send(204, b"")
        if route == STAT:
            path = json.loads(body)["path"]
            test.stats.append(path)
            input_path = f"{test.workdir}/orders.csv"
            if (
                path == input_path
                and test.fault != "directory"
                or test.fault == "missing"
            ):
                return self.send(404, {"code": "not_found", "message": "missing"})
            kind = (
                "FILE_TYPE_DIRECTORY" if test.fault == "directory" else "FILE_TYPE_FILE"
            )
            return self.send(
                200,
                {"entry": {"path": path, "name": path.split("/")[-1], "type": kind}},
            )
        if route == WRITE:
            if test.fault == "write":
                return self.send(
                    503, {"code": 503, "message": "sensitive-server-detail"}
                )
            test.write_path = parse_qs(url.query)["path"][0]
            test.upload = body
            input_path = f"{test.workdir}/orders.csv"
            return self.send(
                200, [{"name": "orders.csv", "path": input_path, "type": "file"}]
            )
        if route == COMMAND:
            payload = gzip.decompress(body[5:]) if body[0] & 1 else body[5:]
            test.command = json.loads(payload)["process"]
            test.timeout_ms = int(self.headers["connect-timeout-ms"])
            code = 7 if test.fault in ("command", "double") else 0
            stream = (
                frame({"event": {"start": {"pid": 91}}})
                + frame({"event": {"end": {"exitCode": code, "exited": True}}})
                + frame({}, 2)
            )
            return self.send(200, stream, "application/connect+json")
        if route == READ:
            if test.fault == "read":
                return self.send(404, {"message": "sensitive-server-detail"})
            test.read_path = parse_qs(url.query)["path"][0]
            data = (
                b"bad"
                if test.fault == "corrupt"
                else b"paid_orders,total_cents\n2,1275\n"
            )
            return self.send(200, data, "application/octet-stream")
        return self.send(400, {"code": 400, "message": "unexpected"})

    do_GET = do_DELETE = do_POST = dispatch


class OrdersTest(unittest.TestCase):
    creation: dict
    upload: bytes
    write_path: str
    read_path: str
    command: dict
    timeout_ms: int

    def setUp(self) -> None:
        self.fault = ""
        self.workdir = orders.WORKDIR
        self.calls = []
        self.versions = []
        self.auth = []
        self.stats = []
        self.output = io.StringIO()
        self.errors = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(redirect_stderr(self.errors))
        server = self.enterContext(RecorderServer(("127.0.0.1", 0), Recorder))
        server.case = self
        worker = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "T6_API_URL": base + "/compat/e2b",
                    "T6_ROUTER_URL": base,
                    "T6_API_KEY": "public-fixture",
                    "T6_TEMPLATE": "base",
                    "E2B_API_KEY": "unrelated-cloud-key",
                    "E2B_API_URL": base + "/wrong",
                    "E2B_SANDBOX_URL": base + "/wrong",
                    "E2B_DEBUG": "true",
                    "E2B_CONNECTION_RETRIES": "4",
                    "E2B_HTTP_VERSION": "2",
                    "NO_PROXY": "127.0.0.1,localhost,::1",
                },
            )
        )
        os.environ.pop("T6_WORKDIR", None)

    def test_default_never_allocates(self) -> None:
        result = subprocess.run(
            [sys.executable, str(Path(orders.__file__))],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(self.calls, [])
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout)["result"], "ready")

    def invoke(self, code=0, state="warm"):
        self.output.seek(0)
        self.output.truncate()
        self.assertEqual(orders.main(["--run", state]), code)
        raw = self.output.getvalue()
        for secret in (
            "opaque-id-17",
            "fixture-token",
            "public-fixture",
            "127.0.0.1",
            "unrelated-cloud-key",
            "sensitive-server-detail",
        ):
            self.assertNotIn(secret, raw + self.errors.getvalue())
        return json.loads(raw)

    def test_abbreviated_run_does_not_allocate(self) -> None:
        with self.assertRaises(SystemExit) as cm:
            orders.main(["--r", "warm"])
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(self.calls, [])

    def test_workflow(self) -> None:
        report = self.invoke()
        self.assertEqual(report["result"], "pass")
        self.assertEqual(report["state"], "warm")
        self.assertEqual(report["delete"], "acknowledged")
        self.assertEqual(report["summary"], {"paid_orders": 2, "total_cents": 1275})
        self.assertEqual(
            set(report["ms"]), {"create", "upload", "command", "download", "delete"}
        )
        self.assertTrue(all(n >= 0 for n in report["ms"].values()))
        self.assertEqual(self.calls, EXPECTED)
        self.assertTrue(all(self.auth))
        self.assertEqual(set(self.versions), {"HTTP/1.1"})
        self.assertEqual(
            self.creation,
            {"templateID": "base", "timeout": 300, "metadata": {}, "envVars": {}},
        )
        self.assertEqual(self.stats, [orders.INPUT, orders.OUTPUT])
        self.assertIn(orders.ORDERS, self.upload)
        self.assertEqual(self.write_path, orders.INPUT)
        self.assertEqual(self.read_path, orders.OUTPUT)
        self.assertEqual(self.command["args"], ["-l", "-c", orders.COMMAND])
        self.assertEqual(self.command["cwd"], orders.WORKDIR)
        self.assertEqual(self.timeout_ms, 15000)

    def test_template_alias_and_cold_label(self) -> None:
        with patch.dict(
            os.environ,
            {
                "T6_TEMPLATE": "approved-alias",
                "T6_API_URL": os.environ["T6_API_URL"] + "/",
                "T6_ROUTER_URL": os.environ["T6_ROUTER_URL"] + "/",
            },
        ):
            report = self.invoke(state="cold")
        self.assertEqual(report["state"], "cold")
        self.assertEqual(self.creation["templateID"], "approved-alias")
        self.assertEqual(self.calls, EXPECTED)

    def test_custom_workdir_for_ubuntu_template(self) -> None:
        for raw_workdir in ("/home/ubuntu", "/home/ubuntu/"):
            with self.subTest(raw_workdir=raw_workdir):
                self.calls.clear()
                self.versions.clear()
                self.auth.clear()
                self.stats.clear()
                self.workdir = "/home/ubuntu"
                with patch.dict(os.environ, {"T6_WORKDIR": raw_workdir}):
                    report = self.invoke(state="warm")
                self.assertEqual(report["result"], "pass")
                self.assertEqual(self.calls, EXPECTED)
                self.assertTrue(all(self.auth))
                self.assertEqual(
                    self.stats,
                    ["/home/ubuntu/orders.csv", "/home/ubuntu/summary.csv"],
                )
                self.assertEqual(self.write_path, "/home/ubuntu/orders.csv")
                self.assertEqual(self.read_path, "/home/ubuntu/summary.csv")
                self.assertEqual(self.command["cwd"], "/home/ubuntu")
                self.assertEqual(self.command["args"], ["-l", "-c", orders.COMMAND])
                self.assertNotIn(
                    "/home/ubuntu", self.output.getvalue() + self.errors.getvalue()
                )

    def test_no_replay_or_delete_on_failed_create(self) -> None:
        self.fault = "create"
        result = self.invoke(1, "cold")
        self.assertEqual(self.calls, [CREATE])
        self.assertEqual(result["failure"]["step"], "create")
        self.assertEqual(result["failure"]["http"], 503)
        self.assertEqual(result["delete"], "no_handle")
        self.assertNotIn("summary", result)

    def test_lost_mutation_replies_are_not_replayed(self) -> None:
        for fault, step, calls, deletion in [
            ("lost_create", "create", [CREATE], "no_handle"),
            ("lost_delete", "delete", EXPECTED, "unconfirmed"),
        ]:
            with self.subTest(fault=fault):
                self.calls.clear()
                self.fault = fault
                report = self.invoke(1)
                self.assertEqual(self.calls, calls)
                self.assertEqual(report["failure"]["step"], step)
                self.assertEqual(report["delete"], deletion)
                self.assertNotIn("summary", report)

    def test_failures_require_cleanup_and_no_success_output(self) -> None:
        for fault, step, count in [
            ("directory", "upload", 2),
            ("write", "upload", 3),
            ("command", "command", 4),
            ("missing", "download", 5),
            ("read", "download", 6),
            ("corrupt", "verify", 6),
            ("delete", "delete", 6),
            ("double", "command", 4),
        ]:
            with self.subTest(fault=fault):
                self.calls.clear()
                self.fault = fault
                report = self.invoke(1)
                self.assertEqual(report["result"], "fail")
                self.assertEqual(report["failure"]["step"], step)
                self.assertEqual(self.calls, EXPECTED[:count] + [DELETE])
                self.assertNotIn("summary", report)
                if fault in ("delete", "double"):
                    self.assertEqual(report["delete"], "unconfirmed")
                else:
                    self.assertEqual(report["delete"], "acknowledged")
                if fault == "double":
                    self.assertEqual(report["delete_failure"]["http"], 503)
                    self.assertEqual(report["command_exit"], 7)

    def test_explicit_configuration_before_create(self) -> None:
        for name, value in [
            ("T6_API_KEY", ""),
            ("T6_API_KEY", "invalid\nkey"),
            ("T6_TEMPLATE", ""),
            ("T6_API_URL", ""),
            ("T6_API_URL", "http://127.0.0.1"),
            ("T6_API_URL", "https://admin:secret@example.invalid/compat/e2b"),
            ("T6_API_URL", "https://example.invalid/compat/e2b?token=abc"),
            ("T6_ROUTER_URL", ""),
            ("T6_ROUTER_URL", "http://example.invalid"),
            ("T6_ROUTER_URL", "https://example.invalid:80000"),
            ("T6_ROUTER_URL", "https://example.invalid/path"),
            ("T6_ROUTER_URL", "https://example.invalid#secret"),
            ("T6_ROUTER_URL", "https://example.invalid\n"),
            ("T6_ROUTER_URL", "https://example.invalid\\path"),
            ("T6_WORKDIR", ""),
            ("T6_WORKDIR", "/"),
            ("T6_WORKDIR", "//"),
            ("T6_WORKDIR", "home/ubuntu"),
            ("T6_WORKDIR", "/home//ubuntu"),
            ("T6_WORKDIR", "/home/ubuntu//"),
            ("T6_WORKDIR", "/home/../etc"),
            ("T6_WORKDIR", "/home/./ubuntu"),
            ("T6_WORKDIR", "/home/ubuntu "),
            ("T6_WORKDIR", "/home/ubuntu\n"),
            ("T6_WORKDIR", "/home/ubuntu?x=1"),
            ("T6_WORKDIR", "/home/ubuntu#frag"),
            ("T6_WORKDIR", "/home\\ubuntu"),
            ("T6_WORKDIR", "/home/用户"),
        ]:
            with self.subTest(name=name, value=value), patch.dict(
                os.environ, {name: value}
            ):
                report = self.invoke(2)
                self.assertEqual(report["result"], "invalid")
                self.assertEqual(report["field"], name)
                self.assertNotIn("example.invalid", self.output.getvalue())
                self.assertNotIn("ubuntu", self.output.getvalue())
                self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
