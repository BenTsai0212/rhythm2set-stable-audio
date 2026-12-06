"""The play-set screen with "The band plays" made into the place where a set is made (#6).

It reuses the toolkit's screen as installed (`mpc_iml.screen`): its `Screen` keeps the
engine connection on ports 6450 and 6451 and serves `/events` and `/control` as before.
Only two things change:

- the page: the toolkit's band block is replaced by ``band.html``, with ``band.css`` added
  to its styles and ``band.js`` after its script. The toolkit's ``#map`` and ``#title``
  stay in the page, hidden, so its script runs unchanged.
- a LIBRARY tab (#27): its button is added after the toolkit's Live tab and its page
  after the toolkit's pages; ``band.js`` shows it and hides it. The toolkit's own tab
  script runs unchanged (a click on LIBRARY leaves it showing PLAY underneath).
- the routes under ``/set/``, answered here before the toolkit's handler.

Every ``/set/`` route asks what the toolkit asks of ``/control``: the screen's own
``Host``, its own ``Origin`` when there is one, and the token it wrote into the page
(the ``X-Screen-Token`` header; the audio route, fed to an ``<audio>`` element, takes it
as ``?token=``). Only ``127.0.0.1`` is bound, as in the toolkit.

Routes: ``GET /set/state`` (with ``field``, what the tempo field shows, #17);
``POST /set/new`` ``{description, tempo}`` (``tempo`` as typed, optional, #17); ``POST /set/again``
``{clip, words, strength}``; ``POST /set/continue``; ``POST /set/remake``;
``POST /set/previous`` ``{clip}``; ``POST /set/live`` (send every clip to Live again);
``POST /set/fire`` ``{clip}`` (launch the clip in Live); ``POST /set/play`` (start Live at
the home verse, #24); ``POST /set/reset`` (stop Live at the start, #24; ``live.note`` says
which way was used); ``POST /set/open`` ``{set}`` (open a set of the library again, #27);
``POST /set/pin`` ``{set, pinned}`` (#27); the library is ``library`` in the state, and
``set`` is an identifier from it, never a path; ``GET /set/audio/<clip>``
(one of the six clip ids, never a path). The state also names the clip the engine is
on (``playing``), read from the toolkit's view of the engine (#14).

With ``choose``, the screen asks the engine for that set once the engine knows it, as
the Live page's set buttons do.

With a Live track, pads 15 and 16 of the MPC press Play and Reset (#28, `pads`): the
engine's ``pad-hits`` replies are watched here, on the server, so the page may be in the
background or closed. What a pad did is printed (``pad 15: Live plays home verse``) and
given in the state as ``pad`` (``n`` goes up with each press, ``text``, ``error``);
``pads`` names the pad of each button (``null`` for none).
"""

import hmac
import json
import queue
import re
import sys
import threading
import time
from collections.abc import Callable, Sequence
from http.server import BaseHTTPRequestHandler
from importlib import resources
from typing import Any, TextIO
from urllib.parse import parse_qs, urlsplit

from mpc_iml.screen import server as toolkit
from mpc_iml.screen.server import TOKEN_HEADER, Screen

from rhythm2set.generate import CLIP_IDS
from rhythm2set.screen.pads import (
    DEFAULT_PLAY_PAD,
    DEFAULT_RESET_PAD,
    PAD_HITS,
    PadButtons,
)
from rhythm2set.screen.workshop import Refused, Workshop, page_tempo

# The band block of the toolkit's page, replaced as a whole.
TOOLKIT_BLOCK = (
    '    <div class="mod">\n'
    '      <div class="modhead"><span class="lab">The band plays</span>'
    '<div class="box sm"><span class="lab">Set</span><b id="title">-</b></div></div>\n'
    '      <div class="session" id="map"></div>\n'
    "    </div>\n"
)
# The toolkit's last tab and the end of its pages, after which the library is added.
TOOLKIT_TAB = (
    '      <button type="button" role="tab" data-page="live" aria-selected="false" '
    'title="Live (3)">Live</button>\n'
)
TOOLKIT_PAGES_END = '   </div>\n  </div>\n  <div class="lane">\n'
LIBRARY_TAB = (
    '      <button type="button" role="tab" data-page="library" aria-selected="false" '
    'title="Library (4)" id="librarytab">Library</button>\n'
)
_TOKEN_MARK = "__SCREEN_TOKEN__"
_MOST_BYTES = 4096
_RANGE = re.compile(r"bytes=(\d*)-(\d*)$")


def _part(name: str) -> str:
    return resources.files("rhythm2set.screen").joinpath(name).read_text(encoding="utf-8")


def page() -> str:
    """The toolkit's page with the band block replaced (before the token is written in)."""
    text = toolkit.page().decode("utf-8")
    for part in (TOOLKIT_BLOCK, TOOLKIT_TAB, TOOLKIT_PAGES_END, "</head>"):
        if text.count(part) != 1:
            raise RuntimeError(
                "the toolkit's page has changed: a part replaced here was not found; "
                "update rhythm2set.screen.server for the pinned toolkit"
            )
    text = text.replace(TOOLKIT_BLOCK, _part("band.html"))
    text = text.replace(TOOLKIT_TAB, TOOLKIT_TAB + LIBRARY_TAB)
    text = text.replace(
        TOOLKIT_PAGES_END,
        "   </div>\n" + _part("library.html") + TOOLKIT_PAGES_END[len("   </div>\n") :],
    )
    text = text.replace("</head>", f"<style>\n{_part('band.css')}</style>\n</head>")
    index = text.rindex("</body>")
    return text[:index] + f"<script>\n{_part('band.js')}</script>\n" + text[index:]


def playing(view: str) -> str | None:
    """The clip the engine is on, from the toolkit's view (its map's ``at`` cell)."""
    try:
        found = json.loads(view) if view else None
        board = found.get("map") if isinstance(found, dict) else None
        if not isinstance(board, dict):
            return None
        names = [str(v.get("name")) for v in board.get("variants", [])]
        for row in board.get("rows", []):
            for name, cell in zip(names, row.get("cells", []), strict=False):
                clip_id = f"{name}-{row.get('level')}"
                if cell.get("state") == "at" and clip_id in CLIP_IDS:
                    return clip_id
    except (ValueError, AttributeError, TypeError):
        return None
    return None


class SetScreen(Screen):
    """The toolkit's `Screen` with the `/set/` routes and the new band block."""

    def __init__(
        self,
        workshop: Workshop,
        *args: Any,
        choose: str | None = None,
        choose_every: float = 0.5,
        play_pad: int = DEFAULT_PLAY_PAD,
        reset_pad: int = DEFAULT_RESET_PAD,
        out: TextIO | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.workshop = workshop
        self.choose = choose
        self._choose_every = choose_every
        self.chosen = threading.Event()
        self.pads = PadButtons(play_pad, reset_pad)
        self._out = out
        self._presses: queue.Queue[str] = queue.Queue()
        self._pressing = 0
        self._pad_lock = threading.Lock()
        self._pad_said: dict[str, Any] | None = None

    def start(self) -> None:
        super().start()
        # The toolkit's server makes a new handler per request from this class; the
        # page is not opened before `start` returns, so no request sees the old one.
        assert self._http is not None
        self._http.RequestHandlerClass = _handler(self)
        if self.choose is not None:
            threading.Thread(target=self._choose, daemon=True).start()
        threading.Thread(target=self._press_pads, daemon=True).start()

    # --- pads 15 and 16 (#28) -------------------------------------------------------------

    def reply(self, address: str, args: Sequence[Any]) -> None:
        super().reply(address, args)
        if address != PAD_HITS or not self.workshop.link.on:
            return
        for name in self.pads.heard(args):
            with self._pad_lock:
                self._pressing += 1
            self._presses.put(name)

    def _press_pads(self) -> None:
        """Press the buttons one at a time, off the thread that receives the replies."""
        while True:
            name = self._presses.get()
            try:
                self._press(name)
            finally:
                with self._pad_lock:
                    self._pressing -= 1

    def _press(self, name: str) -> None:
        pad = self.pads.pads[name]
        error = False
        try:
            if name == "play":
                self.workshop.play()
                text = "Live plays home verse"
            else:
                text = self.workshop.reset(announce=False)
        except Refused as refused:
            text, error = str(refused), True
        except Exception as problem:  # a press must never stop the thread
            text, error = f"{type(problem).__name__}: {problem}", True
        line = f"pad {pad}: {text}"
        if not error:
            self.workshop.link.note(line)
        with self._pad_lock:
            n = (self._pad_said or {}).get("n", 0) + 1
            self._pad_said = {"n": n, "text": line, "error": error}
        print(line, file=self._out or sys.stdout, flush=True)

    def pad_state(self) -> dict[str, Any]:
        """``pad`` (the last press, or ``None``) and ``pads`` for the page's state."""
        with self._pad_lock:
            said = dict(self._pad_said) if self._pad_said is not None else None
        on = self.workshop.link.on
        return {
            "pad": said,
            "pads": {k: v if on and v else None for k, v in self.pads.pads.items()},
        }

    def wait_pads(self, seconds: float = 10.0) -> None:
        """Wait until the presses asked for are done (for tests)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            with self._pad_lock:
                if self._pressing == 0:
                    return
            time.sleep(0.01)

    def _choose(self) -> None:
        """Ask for the set once the engine has said it has it; once only."""
        while not self.closed and not self.chosen.is_set():
            try:
                self.control("live", "set", [str(self.choose)])
            except ValueError:
                self.chosen.wait(self._choose_every)  # the engine has not said it has the set yet
                continue
            self.chosen.set()

    def close(self) -> None:
        super().close()
        self.workshop.wait(0.5)
        self.workshop.link.wait(0.5)


def _handler(screen: SetScreen) -> Callable[..., BaseHTTPRequestHandler]:
    body = page().replace(_TOKEN_MARK, screen.token).encode("utf-8")
    base: Any = toolkit._handler(screen)
    workshop = screen.workshop

    class Handler(base):  # type: ignore[misc]
        def _host_ok(self) -> bool:
            if self.headers.get("Host") != screen.address:
                return False
            origin = self.headers.get("Origin")
            return origin is None or origin == f"http://{screen.address}"

        def _token_ok(self, token: str) -> bool:
            return hmac.compare_digest(token.encode(), screen.token.encode())

        def do_GET(self) -> None:
            url = urlsplit(self.path)
            if url.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif url.path == "/set/state":
                if not (self._host_ok() and self._token_ok(self.headers.get(TOKEN_HEADER) or "")):
                    self._answer(403, {"error": "refused: not the screen's own page"})
                    return
                self._answer(200, _state(screen))
            elif url.path.startswith("/set/audio/"):
                token = (parse_qs(url.query).get("token") or [""])[0]
                if not (self._host_ok() and self._token_ok(token)):
                    self._answer(403, {"error": "refused: not the screen's own page"})
                    return
                self._audio(url.path.removeprefix("/set/audio/"))
            elif url.path.startswith("/set/"):
                self._answer(405, {"error": "use POST"})
            else:
                super().do_GET()

        def do_POST(self) -> None:
            path = urlsplit(self.path).path
            if not path.startswith("/set/"):
                super().do_POST()
                return
            if not self._own():
                self._answer(403, {"error": "refused: not the screen's own page"})
                return
            try:
                asked = self._json()
                if path == "/set/new":
                    tempo = asked.get("tempo")
                    workshop.new_set(
                        str(asked.get("description", "")),
                        None if tempo is None else page_tempo(tempo),
                    )
                elif path == "/set/again":
                    workshop.again(
                        str(asked.get("clip", "")),
                        str(asked.get("words", "")),
                        _strength(asked.get("strength")),
                    )
                elif path == "/set/continue":
                    workshop.continue_set()
                elif path == "/set/remake":
                    workshop.remake()
                elif path == "/set/previous":
                    workshop.back(str(asked.get("clip", "")))
                elif path == "/set/live":
                    workshop.send_to_live()
                elif path == "/set/fire":
                    workshop.fire(str(asked.get("clip", "")))
                elif path == "/set/play":
                    workshop.play()
                elif path == "/set/reset":
                    workshop.reset()
                elif path == "/set/open":
                    workshop.open_set(asked.get("set"))
                elif path == "/set/pin":
                    workshop.pin_set(asked.get("set"), asked.get("pinned"))
                else:
                    self._answer(404, {"error": "not found"})
                    return
            except Refused as refused:
                self._answer(refused.status, {"error": str(refused)})
                return
            self._answer(200, _state(screen))

        def _json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = -1
            if length == 0:
                return {}
            if not 0 < length <= _MOST_BYTES:
                raise Refused("expected a small JSON body")
            try:
                asked = json.loads(self.rfile.read(length))
            except ValueError:
                raise Refused("expected a JSON body") from None
            if not isinstance(asked, dict):
                raise Refused("expected a JSON object")
            return asked

        def _audio(self, clip_id: str) -> None:
            path = workshop.audio(clip_id) if clip_id in CLIP_IDS else None
            if path is None:
                self._answer(404, {"error": "no such clip in the open set"})
                return
            data = path.read_bytes()
            start, end = 0, len(data) - 1
            asked = _RANGE.match(self.headers.get("Range") or "")
            status = 200
            if asked and data:
                first, last = asked.groups()
                if first:
                    start = int(first)
                    end = min(int(last), end) if last else end
                elif last:
                    start = max(len(data) - int(last), 0)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(data)}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
            part = data[start : end + 1]
            self.send_response(status)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(part)))
            self.send_header("Cache-Control", "no-store")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.end_headers()
            self.wfile.write(part)

    return Handler


def _state(screen: SetScreen) -> dict[str, Any]:
    state = screen.workshop.state()
    state["playing"] = playing(screen.current()[1])
    state.update(screen.pad_state())
    return state


def _strength(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise Refused("strength must be a number from 0.5 to 1")
    if not 0.5 <= value <= 1:
        raise Refused("strength must be from 0.5 to 1")
    return float(value)
