"""Unit tests for the PackStudio Python sidecar stub service."""

from __future__ import annotations

import io
import json
import unittest

from packstudio_sidecar import SERVICE_NAME, __version__
from packstudio_sidecar.server import handle_request, serve_stdio


class SidecarServerTest(unittest.TestCase):
    def test_version_request(self) -> None:
        resp, should_exit = handle_request({"id": 1, "method": "version"})
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["id"], 1)
        self.assertEqual(resp["result"]["service"], SERVICE_NAME)
        self.assertEqual(resp["result"]["version"], __version__)
        self.assertEqual(resp["result"]["unit"], "mm")

    def test_unknown_method(self) -> None:
        resp, should_exit = handle_request({"id": 2, "method": "does_not_exist"})
        self.assertFalse(should_exit)
        self.assertFalse(resp["ok"])
        self.assertEqual(resp["error"]["code"], "METHOD_NOT_FOUND")

    def test_stdio_loop(self) -> None:
        stdin = io.StringIO(
            '{"id": 10, "method": "version"}\n{"id": 11, "method": "shutdown"}\n'
        )
        stdout = io.StringIO()
        code = serve_stdio(stdin=stdin, stdout=stdout)
        self.assertEqual(code, 0)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["result"]["version"], __version__)
        self.assertEqual(lines[1]["result"]["status"], "shutting_down")


if __name__ == "__main__":
    unittest.main()
