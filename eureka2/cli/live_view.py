"""Live web view of the carriage position (standard library only, works offline).

The CLI process owns the serial port, so it is also the web server: the
serial read loops (Table.wait_done, log_run.run_and_log) call point() with
every position they get, and a browser page (live.html) receives them as
Server-Sent Events from GET /events.

Positions are rail coordinates in mm (carriage centre, 0 = motor-end rail
end). A "session" is one move, run or sine test: its points are kept with
their time since the session start, so the page can plot the whole run.

The page's Filter panel asks for JSON (filter_lab.py, needs scipy):
    GET  /api/filter?hp=0.3&order=4   original vs high-passed displacement + numbers
    GET  /api/fps?hp=0.3&order=4      FPS simulator on that motion (about 2 s)
    POST /api/apply {"hp", "order"}   write the profile files (flash the firmware after)
They are refused (409) while the table moves, so the serial loop keeps the CPU.

Events sent to the page:
    session  {meta, pts}       new session (meta None = none yet); pts = [[t_s, x_mm], ...]
    pts      [[t_s, x_mm], ...]  points appended to the current session
    state    {rail, pos, ref, end}  config, idle position, reference flag, end reason
"""

import json
import pathlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PAGE = pathlib.Path(__file__).resolve().parent / "live.html"
PUSH_S = 0.03  # batch points for this long before pushing them to the page
RAIL_DEFAULT = dict(start_mm=393.0, min_mm=105.0, max_mm=560.0)  # firmware DEFAULTS


class NullView:
    """Stand-in when the live view is off: every call does nothing."""

    active = False

    def set_rail(self, cfg):
        pass

    def begin(self, kind, label, cfg, duration=None, cmd=None, trace=None):
        pass

    def point(self, x, t=None, ref=None):
        pass

    def end(self, reason):
        pass


class LiveView(NullView):
    active = True

    def __init__(self, port=8765, host="127.0.0.1"):
        self._cond = threading.Condition()
        self._version = 0       # bumped on every change; the event streams wait on it
        self._state_version = 0  # bumped when the 'state' event changes
        self._epoch = 0          # bumped when a session begins
        self._meta = None
        self._pts = []
        self._t0 = 0.0
        self._rail, self._pos, self._ref, self._end = None, None, None, None
        self.clients = 0  # open pages
        view = self

        class Handler(BaseHTTPRequestHandler):
            def send_json(self, code, obj):
                body = json.dumps(obj, separators=(",", ":")).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def api(self, name, query):
                if view.moving():
                    return self.send_json(409, dict(error="the table is moving: try again after the run"))
                try:
                    import filter_lab  # numpy + scipy: only loaded when the panel is used
                    hp, order = float(query["hp"]), int(query["order"])
                    if name == "filter":
                        out = filter_lab.summary(hp, order, view.rail())
                    elif name == "fps":
                        out = filter_lab.fps(hp, order)
                    else:
                        out = filter_lab.apply(hp, order, view.rail())
                except ImportError as e:
                    return self.send_json(500, dict(error=f"{e.name} is missing: pip install -r ../tools/requirements.txt"))
                except KeyError as e:
                    return self.send_json(400, dict(error=f"missing parameter {e}"))
                except ValueError as e:
                    return self.send_json(400, dict(error=str(e)))
                self.send_json(200, out)

            def do_POST(self):
                if self.path != "/api/apply":
                    return self.send_error(404)
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                except ValueError:
                    return self.send_json(400, dict(error="bad JSON"))
                self.api("apply", body)

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path in ("/api/filter", "/api/fps"):
                    self.api(url.path[5:], {k: v[0] for k, v in parse_qs(url.query).items()})
                elif self.path in ("/", "/index.html"):
                    body = PAGE.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/events":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    try:
                        view._stream(self.wfile)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                else:
                    self.send_error(404)

            def log_message(self, *args):
                pass

        for p in range(port, port + 10):  # next free port if this one is taken
            try:
                self._server = ThreadingHTTPServer((host, p), Handler)
                break
            except OSError:
                continue
        else:
            raise OSError(f"no free port in {port}..{port + 9} for the live view")
        self._server.daemon_threads = True
        self.url = f"http://{host}:{self._server.server_port}/"  # not localhost: may resolve to ::1
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    # ---- called from the serial side ------------------------------------------

    def _changed(self, state=False):
        self._version += 1
        if state:
            self._state_version += 1
        self._cond.notify_all()

    def set_rail(self, cfg):
        """cfg: the firmware config (start_mm, min_mm, max_mm, ref_mm)."""
        rail = {k: cfg[k] for k in ("start_mm", "min_mm", "max_mm", "ref_mm") if k in cfg}
        with self._cond:
            if rail != self._rail:
                self._rail = rail
                self._changed(state=True)

    def begin(self, kind, label, cfg, duration=None, cmd=None, trace=None):
        """New session. kind: 'run' | 'sine' | 'move' | 'preview' | 'replay' (the last two
        without an ESP32, see replay.py). cmd: (t_s, mm from start) arrays of the commanded
        motion, shown behind the measured one. trace: legend of the measured line."""
        self.set_rail(cfg)
        meta = dict(kind=kind, label=label, start_mm=cfg["start_mm"], duration=duration, cmd=None,
                    trace=trace or "executed (step counter)")
        if cmd is not None:
            meta["cmd"] = [[round(float(a), 3), round(float(b), 2)] for a, b in zip(*cmd)]
        with self._cond:
            self._meta, self._pts, self._end = meta, [], None
            self._t0 = time.monotonic()
            self._epoch += 1
            self._changed(state=True)

    def point(self, x, t=None, ref=None):
        """Carriage at rail x [mm]. t = seconds since the session start (None: now).
        Outside a session only the current position is updated."""
        with self._cond:
            live = self._meta is not None and self._end is None
            if live:
                if t is None:
                    t = time.monotonic() - self._t0
                self._pts.append([round(t, 4), round(x, 3)])
            state = (not live and x != self._pos) or (ref is not None and ref != self._ref)
            self._pos = x
            if ref is not None:
                self._ref = ref
            self._changed(state=state)

    def end(self, reason):
        with self._cond:
            if self._meta is not None and self._end is None:
                self._end = reason
                self._changed(state=True)

    def moving(self):
        """True during a move, run or sine test (not a preview or replay)."""
        with self._cond:
            return self._meta is not None and self._end is None and self._meta["kind"] in ("run", "sine", "move")

    def rail(self):
        """Soft limits and start position for the Filter panel (firmware defaults until known)."""
        with self._cond:
            return {k: float((self._rail or {}).get(k, v)) for k, v in RAIL_DEFAULT.items()}

    def wait_for_viewer(self, timeout):
        """True once a page is connected (False after timeout s)."""
        with self._cond:
            return self._cond.wait_for(lambda: self.clients > 0, timeout=timeout)

    # ---- one event stream per open page -------------------------------------------

    def _stream(self, out):
        with self._cond:
            self.clients += 1
            self._cond.notify_all()
        try:
            self._send_events(out)
        finally:
            with self._cond:
                self.clients -= 1

    def _send_events(self, out):
        def send(event, data):
            out.write(f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode())

        seen, state_seen, epoch_seen, sent = -1, -1, -1, 0
        out.write(b"retry: 1000\n\n")
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._version != seen, timeout=5.0)
                seen = self._version
                epoch, n = self._epoch, len(self._pts)
                if epoch != epoch_seen:
                    session = dict(meta=self._meta, pts=self._pts[:n])
                    new = None
                else:
                    session, new = None, self._pts[sent:n]
                state = None
                if self._state_version != state_seen:
                    state_seen = self._state_version
                    state = dict(rail=self._rail, pos=self._pos, ref=self._ref, end=self._end)
            if session is not None:
                send("session", session)
                epoch_seen = epoch
            elif new:
                send("pts", new)
            sent = n
            if state is not None:
                send("state", state)
            if session is None and not new and state is None:
                out.write(b": keepalive\n\n")
            out.flush()
            time.sleep(PUSH_S)
