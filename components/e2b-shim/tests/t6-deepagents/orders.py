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

"""Run a deterministic Deep Agents backend workflow for OSEP-0027 T6."""

import argparse
import hashlib
import json
import logging
import os
import platform
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

WORKDIR = "/home/user"
INPUT = f"{WORKDIR}/orders.csv"
OUTPUT = f"{WORKDIR}/summary.csv"
ORDERS = """item,status,cents
茶,paid,1200
café,refunded,400
pencil,paid,75
""".encode()
SUMMARY = b"paid_orders,total_cents\n2,1275\n"
COMMAND = (
    """LC_ALL=C awk -F, '$2 == "paid" { n++; total += $3 } """
    """END { print "paid_orders,total_cents"; print n "," total }' """
    "orders.csv > summary.csv"
)


def setting(name: str, path: str | None = None) -> str:
    value = os.environ.get(name, "")
    if not value or not value.isascii() or not value.isprintable() or " " in value:
        raise ValueError(name)
    if path is None:
        return value

    # Never let an empty override select the SDK's hosted endpoints.
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError(name) from None
    loopback = url.hostname in ("127.0.0.1", "localhost", "::1")
    if (
        not url.hostname
        or not (url.scheme == "https" or (loopback and url.scheme == "http"))
        or url.path not in (path, path + "/")
        or url.username is not None
        or port == 0
        or url.netloc.endswith(":")
        or any(char in value for char in "?#\\")
    ):
        raise ValueError(name)
    return value.removesuffix("/")


def workdir_setting(name: str = "T6_WORKDIR") -> str:
    if name not in os.environ:
        return WORKDIR
    value = os.environ[name]
    if (
        not value
        or not value.isascii()
        or not value.isprintable()
        or any(char.isspace() for char in value)
        or any(char in value for char in "?#\\")
        or not value.startswith("/")
    ):
        raise ValueError(name)
    normalized = value.removesuffix("/")
    if not normalized:
        raise ValueError(name)
    parts = normalized[1:].split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(name)
    return normalized


def check_versions() -> dict:
    if sys.version_info[:2] != (3, 12):
        raise ValueError("python")
    versions = {"python": platform.python_version()}
    for line in Path(__file__).with_name("requirements.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, pin = line.split("==")
        try:
            if version(name) != pin:
                raise ValueError(name)
        except PackageNotFoundError:
            raise ValueError(name) from None
        if name in ("e2b", "deepagents", "langchain-e2b"):
            versions[name] = pin
    return versions


def failure(step: str, exc: Exception) -> dict:
    # Never serialize SDK messages, which may contain URLs or server responses.
    data: dict = {"step": step, "type": type(exc).__name__}
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and 100 <= status <= 599:
        data["http"] = status
    return data


@contextmanager
def stage(report: dict, name: str):
    """Keep the original failure even when the subsequent deletion also fails."""
    start = perf_counter()
    try:
        yield
    except Exception as exc:
        key = "delete_failure" if "failure" in report else "failure"
        report[key] = failure(name, exc)
        raise
    finally:
        if name not in ("backend", "verify"):
            report["ms"][name] = round((perf_counter() - start) * 1000, 2)


def execute(
    report: dict, config: dict, workdir: str, sandbox_cls, backend_cls
) -> None:
    input_path = f"{workdir}/orders.csv"
    output_path = f"{workdir}/summary.csv"
    report.update(ms={}, delete="no_handle")
    with stage(report, "create"):
        sandbox = sandbox_cls.create(
            **config,
            timeout=300,
            request_timeout=60,
            http_version="1.1",
            retries=0,
            debug=False,
        )

    try:
        with stage(report, "backend"):
            report["id_sha256_16"] = hashlib.sha256(
                sandbox.sandbox_id.encode()
            ).hexdigest()[:16]
            backend = backend_cls(sandbox=sandbox, workdir=workdir)

        with stage(report, "upload"):
            (upload,) = backend.upload_files([(input_path, ORDERS)])
            if upload.error:
                raise RuntimeError

        with stage(report, "command"):
            result = backend.execute(COMMAND, timeout=15)
            report["command_exit"] = result.exit_code
            if result.exit_code != 0 or result.truncated:
                raise RuntimeError

        with stage(report, "download"):
            (download,) = backend.download_files([output_path])
            if download.error:
                raise RuntimeError
        with stage(report, "verify"):
            if download.content != SUMMARY:
                raise ValueError
    finally:
        report["delete"] = "unconfirmed"
        with stage(report, "delete"):
            if not sandbox.kill(retries=0):
                raise RuntimeError
            report["delete"] = "acknowledged"

    report.update(result="pass", summary={"paid_orders": 2, "total_cents": 1275})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="Check T6 settings offline. Use --run to allocate one sandbox.",
    )
    parser.add_argument(
        "--run",
        choices=("warm", "cold", "fixture"),
        help="Operator-supplied state. This does not prepare a template.",
    )
    state = parser.parse_args(argv).run
    report: dict = {"scenario": "T6", "state": state or "check"}
    try:
        report["versions"] = check_versions()
        config = {
            "api_url": setting("T6_API_URL", "/compat/e2b"),
            "sandbox_url": setting("T6_ROUTER_URL", ""),
            "api_key": setting("T6_API_KEY"),
            "template": setting("T6_TEMPLATE"),
        }
        workdir = workdir_setting()
    except ValueError as exc:
        report.update(result="invalid", field=str(exc))
    else:
        # E2B reads its connection retry budget when the module is imported.
        os.environ.update(
            E2B_CONNECTION_RETRIES="0",
            E2B_HTTP_VERSION="1.1",
            LANGSMITH_TRACING="false",
            LANGCHAIN_TRACING_V2="false",
        )
        previous = logging.root.manager.disable
        try:
            logging.disable(logging.CRITICAL)
            with (
                open(os.devnull, "w") as sink,
                redirect_stdout(sink),
                redirect_stderr(sink),
            ):
                from e2b import Sandbox
                from langchain_e2b import E2BSandbox

                if state:
                    report["started_utc"] = datetime.now(UTC).isoformat(
                        timespec="milliseconds"
                    )
                    execute(report, config, workdir, Sandbox, E2BSandbox)
                else:
                    report["result"] = "ready"
        except Exception as exc:  # noqa: BLE001 - CLI boundary must redact SDK errors
            report["result"] = "fail"
            report.setdefault("failure", failure("runner", exc))
        finally:
            logging.disable(previous)

    print(json.dumps(report, sort_keys=True))
    return {"ready": 0, "pass": 0, "fail": 1, "invalid": 2}[report["result"]]


if __name__ == "__main__":
    sys.exit(main())
