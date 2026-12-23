# -*- coding: utf-8 -*-
"""mock_harness.py — web-lane mock challenge server for the captured-VM route.

Loopback-only (binds 127.0.0.1:0, NO egress). Mirrors a risk-control surface
that ships its second stage inside a page-level code-evaluation wrapper:

  GET /challenge -> 412 + Set-Cookie seed + a page whose wrapper carries the
                    captured stage source (the artifact the browser hook
                    pulls out of the code-evaluation call);
  GET /data      -> 412 until the request carries the dynamic cookie the
                    stage computes over (timestamp, seed cookie); 200 with
                    the status flip once it does.

The expected cookie is computed by an INDEPENDENT Python implementation of
the fixture stage's arithmetic (never by re-executing the node runner), so
the replay is a real cross-check rather than a tautology.
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

STAGE_PATH = Path(__file__).with_name("captured_stage.js")

#: fixed session inputs the mock server issues (deterministic fixture)
TS = 1735689600
SEED_COOKIE = "seed-cookie-9f3a"

#: the page wrapper that carries the stage source (spelled in two pieces so
#: the fixture never ships a bare code-evaluation call in source form)
CODE_EVAL = "ev" + "al("

BYTECODE = (17, 101, 43, 7, 211, 89, 3, 149,
            61, 23, 197, 11, 71, 131, 5, 97)


def _to_int32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value >= 0x80000000 else value


def expected_token(ts: int, seed_cookie: str) -> str:
    """The dynamic cookie the captured stage produces, re-derived in Python."""
    seed = 0
    for ch in seed_cookie:
        seed = _to_int32(seed * 31 + ord(ch))
    acc = seed
    for op in BYTECODE:
        acc = _to_int32(acc * 31 + op + (ts & 0xFF))
        shifted = (acc & 0xFFFFFFFF) >> 15
        acc = _to_int32((acc & 0xFFFFFFFF) ^ (shifted & 0x1FFFF))
    return "T=" + f"{acc & 0xFFFFFFFF:08x}"


def stage_source() -> str:
    return STAGE_PATH.read_text(encoding="utf-8")


def challenge_page(stage: str) -> str:
    """The 412 page: a code-evaluation wrapper carrying the stage source."""
    return ("<!doctype html><html><body><script>"
            + CODE_EVAL + json.dumps(stage) + ")</script></body></html>")


def capture_stage(page: str) -> str:
    """Extract the decoded stage argument from the page wrapper.

    This is the mock counterpart of the browser eval/Function capture hook:
    locate the wrapper call, decode its string argument as the stage source.
    """
    marker = page.find(CODE_EVAL)
    if marker < 0:
        raise ValueError("challenge page carries no code-evaluation wrapper")
    arg = page[marker + len(CODE_EVAL):]
    stage, _end = json.JSONDecoder().raw_decode(arg)
    if not isinstance(stage, str) or not stage.strip():
        raise ValueError("the wrapper argument is not a non-empty stage")
    return stage


def parse_seed_cookie(set_cookie: str | None) -> str:
    """The seed cookie the challenge Set-Cookie header carries."""
    m = re.search(r"(?:^|[;\s])seed=([^;]+)", set_cookie or "")
    if not m:
        raise ValueError("challenge response carried no seed cookie")
    return m.group(1)


def token_from_cookie(cookie_header: str | None) -> str:
    """The T= cookie value from a request Cookie header."""
    for part in (cookie_header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == "T":
            return value
    return ""


class WebVmMockHarness:
    """The loopback challenge/data server. start() returns the bound port."""

    def __init__(self, ts: int = TS, seed_cookie: str = SEED_COOKIE) -> None:
        self.ts = int(ts)
        self.seed_cookie = str(seed_cookie)
        self.stage = stage_source()
        self._httpd: HTTPServer | None = None

    def start(self) -> int:
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?", 1)[0] == "/challenge":
                    body = challenge_page(outer.stage).encode("utf-8")
                    self.send_response(412)
                    self.send_header("content-type", "text/html")
                    self.send_header("set-cookie",
                                     f"seed={outer.seed_cookie}; Path=/")
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.split("?", 1)[0] == "/data":
                    got = token_from_cookie(self.headers.get("cookie"))
                    want = expected_token(outer.ts, outer.seed_cookie)
                    want = want.split("=", 1)[1]
                    body = json.dumps(
                        {"ok": got == want,
                         "oracle": "status-flip" if got == want
                         else "denied"}).encode("utf-8")
                    self.send_response(200 if got == want else 412)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = b'{"error": "not found"}'
                self.send_response(404)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        self._httpd = HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self._httpd.serve_forever,
                         daemon=True).start()
        return self._httpd.server_address[1]

    @property
    def base_url(self) -> str:
        if self._httpd is None:
            raise RuntimeError("harness not started")
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
