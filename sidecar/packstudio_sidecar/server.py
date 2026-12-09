"""Minimal stdio JSON-Lines RPC server for the PackStudio Python sidecar.

Slice 01 exposes only lifecycle/version introspection methods and no geometry
business logic. All future geometric quantities use millimetres (mm).
"""

from __future__ import annotations

import json
import os
import platform
import sys
from typing import Any, TextIO

from . import PROTOCOL_VERSION, SERVICE_NAME, __version__


def handle_request(request: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Handle one JSON-RPC-like request object.

    Returns `(response_dict, should_exit)`.
    """
    req_id = request.get("id")
    method = request.get("method")

    if method == "version":
        return (
            {
                "id": req_id,
                "ok": True,
                "result": {
                    "service": SERVICE_NAME,
                    "version": __version__,
                    "protocol_version": PROTOCOL_VERSION,
                    "python_version": platform.python_version(),
                    "pid": os.getpid(),
                    "unit": "mm",
                },
            },
            False,
        )

    if method == "ping":
        return (
            {
                "id": req_id,
                "ok": True,
                "result": {"status": "pong", "pid": os.getpid()},
            },
            False,
        )

    if method == "shutdown":
        return (
            {
                "id": req_id,
                "ok": True,
                "result": {"status": "shutting_down"},
            },
            True,
        )

    return (
        {
            "id": req_id,
            "ok": False,
            "error": {
                "code": "METHOD_NOT_FOUND",
                "message": f"Unknown method: {method!r}",
            },
        },
        False,
    )


def serve_stdio(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> int:
    """Serve newline-delimited JSON requests until EOF or `shutdown`."""
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue

        try:
            payload = json.loads(line)
            if not isinstance(payload, dict):
                raise ValueError("Request must be a JSON object")
        except (json.JSONDecodeError, ValueError) as exc:
            response: dict[str, Any] = {
                "id": None,
                "ok": False,
                "error": {
                    "code": "INVALID_JSON",
                    "message": str(exc),
                },
            }
            should_exit = False
        else:
            response, should_exit = handle_request(payload)

        stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        stdout.flush()

        if should_exit:
            break

    return 0
