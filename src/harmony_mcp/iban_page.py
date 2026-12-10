"""A one-time web page on this computer where the customer types the IBAN.

For apps that cannot show an MCP form (Claude Desktop, December 2026). The tool returns a
link such as http://127.0.0.1:53817/iban/<one-time code>; the customer opens it, types the
IBAN, and the next tool call picks it up. The assistant only ever sees the masked IBAN.

It is the idea of MCP's URL-mode elicitation, done by the server itself. In production the
link would point to a page hosted by Harmony instead of this computer.

Safety:
  * Listens on 127.0.0.1 only, on a free port chosen by the OS.
  * Each link has a random code (128 bits), works once, and expires after 15 minutes.
  * Requests whose Host header is not this address are refused (DNS-rebinding guard).
  * A form posted from another site is refused (CSRF guard: Sec-Fetch-Site and Origin), even
    if that site somehow knows the link.
  * Not a defence against malware running as the same user: that can read the link anyway.
  * Nothing is logged except the request line's status; never the IBAN, never the code.
"""

import html
import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from harmony_mcp.masking import mask_iban
from harmony_mcp.rules import iban_ok

log = logging.getLogger("harmony_mcp.iban_page")

LINK_TTL_SECONDS = 15 * 60
MAX_BODY_BYTES = 2048


@dataclass
class _Link:
    created: float
    iban: str | None = None  # set once the customer has saved a valid IBAN


class IbanLinks:
    """The one-time links and the small web server behind them. Started on first use."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._lock = threading.Lock()
        self._links: dict[str, _Link] = {}
        self._current: str | None = None  # the open link, reused until used or expired
        self._server: ThreadingHTTPServer | None = None

    # --- used by the tools ----------------------------------------------------------------

    def link(self) -> str:
        """The URL of the open link, creating one (and starting the server) if needed."""
        with self._lock:
            self._drop_expired()
            if self._current is None or self._current not in self._links:
                self._current = secrets.token_urlsafe(16)
                self._links[self._current] = _Link(created=self._now())
            code = self._current
        return f"{self._base_url()}/iban/{code}"

    def take_entered(self) -> str | None:
        """The IBAN the customer saved on the page, if any. Each IBAN is handed out once."""
        with self._lock:
            self._drop_expired()
            for code, entry in list(self._links.items()):
                if entry.iban is not None:
                    del self._links[code]
                    if self._current == code:
                        self._current = None
                    return entry.iban
        return None

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # --- used by the page -----------------------------------------------------------------

    def _open_link(self, code: str) -> _Link | None:
        with self._lock:
            self._drop_expired()
            entry = self._links.get(code)
            return entry if entry is not None and entry.iban is None else None

    def _save(self, code: str, iban: str) -> bool:
        with self._lock:
            entry = self._links.get(code)
            if entry is None or entry.iban is not None:
                return False
            entry.iban = iban
            return True

    # --- internals ------------------------------------------------------------------------

    def _drop_expired(self) -> None:
        cutoff = self._now() - LINK_TTL_SECONDS
        for code in [c for c, e in self._links.items() if e.created < cutoff]:
            del self._links[code]

    def _base_url(self) -> str:
        if self._server is None:
            self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self))
            self._server.daemon_threads = True
            threading.Thread(target=self._server.serve_forever, daemon=True).start()
            log.info("IBAN page listening on 127.0.0.1:%s", self._server.server_port)
        return f"http://127.0.0.1:{self._server.server_port}"


# --- the page ---------------------------------------------------------------------------

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Enter your IBAN (TEST)</title>
<style>
 body {{ font: 16px/1.5 -apple-system, system-ui, sans-serif; max-width: 34rem;
        margin: 3rem auto; padding: 0 1rem; color: #1a1a1a; }}
 input {{ font: inherit; width: 100%; padding: .5rem; box-sizing: border-box; }}
 button {{ font: inherit; margin-top: 1rem; padding: .5rem 1.25rem; }}
 .note {{ color: #555; font-size: .9rem; }} .error {{ color: #b00020; }}
</style></head><body>
<h1>Bank account for the direct debit</h1>
<p>Harmony device insurance demo. <strong>TEST only</strong>: no real policy, no real debit.</p>
{body}
<p class="note">This page runs on your own computer. The IBAN goes to the insurance tool;
the AI assistant is shown only the last 4 characters. The link works once and expires
after 15 minutes.</p>
</body></html>
"""

FORM = """<form method="post" autocomplete="off">
<label for="iban">IBAN</label>
<input id="iban" name="iban" placeholder="NL91 ABNA 0417 1643 00" required maxlength="42"
       autocomplete="off" spellcheck="false" autofocus>
{error}
<button type="submit">Save</button>
</form>"""


def _handler_for(links: IbanLinks) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "harmony-iban-page"

        def log_message(self, format: str, *args) -> None:  # noqa: A002 (stdlib signature)
            pass  # the default logs the path, which holds the one-time code

        def _send(self, status: int, body: str) -> None:
            data = PAGE.format(body=body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
            )
            self.end_headers()
            self.wfile.write(data)

        def _code(self) -> str | None:
            """The link's code, or None if the request is not for this server or path."""
            expected_host = f"127.0.0.1:{self.server.server_address[1]}"
            if self.headers.get("Host") != expected_host:
                return None
            prefix = "/iban/"
            if not self.path.startswith(prefix) or "?" in self.path:
                return None
            return self.path[len(prefix) :]

        def _gone(self) -> None:
            self._send(
                404,
                "<p class='error'>This link has expired or was already used. "
                "Ask the assistant for a new one.</p>",
            )

        def do_GET(self) -> None:
            code = self._code()
            if code is None or links._open_link(code) is None:
                return self._gone()
            self._send(200, FORM.format(error=""))

        def _cross_site(self) -> bool:
            """True for a form posted from another site (CSRF). Current browsers send
            Sec-Fetch-Site; older ones only Origin. Because the page sets no-referrer, a
            same-origin post may carry `Origin: null`, so that value is allowed."""
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if fetch_site is not None and fetch_site not in ("same-origin", "none"):
                return True
            origin = self.headers.get("Origin")
            own_origin = f"http://127.0.0.1:{self.server.server_address[1]}"
            return origin is not None and origin not in (own_origin, "null")

        def do_POST(self) -> None:
            code = self._code()
            if code is None or links._open_link(code) is None:
                return self._gone()
            if self._cross_site():
                return self._send(403, "<p class='error'>Refused: sent from another site.</p>")
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                return self._send(413, "<p class='error'>Too much data.</p>")
            fields = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            iban = (fields.get("iban") or [""])[0].replace(" ", "").upper()
            if not iban_ok(iban):
                error = "<p class='error'>That is not a valid IBAN. Please check it.</p>"
                return self._send(200, FORM.format(error=error))
            if not links._save(code, iban):
                return self._gone()
            masked = html.escape(mask_iban(iban))
            self._send(
                200,
                f"<p><strong>Saved: {masked}.</strong> You can close this page. "
                "Go back to the assistant and say you are done.</p>",
            )

    return Handler
