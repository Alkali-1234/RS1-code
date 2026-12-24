#!/usr/bin/env python3
"""Shake table CLI: the laptop tells the ESP32 what to do over USB serial.

Usage:
    python shake.py                 interactive menu
    python shake.py setup           direction test -> left reference -> start position
    python shake.py dirtest         direction test only
    python shake.py status | config | start | off
    python shake.py setref [MM]     force the reference: the carriage is HERE, at x = MM
                                    (default ref_mm); no setup steps, no motion
    python shake.py jog MM [SPEED]  move MM mm (+ = right) at SPEED mm/s
    python shake.py run [PCT]       El Centro + run record (same as log_run.py)
    python shake.py sine F A [CYC]  sine test + record: F Hz, A mm amplitude
    python shake.py set KEY VALUE   e.g. set start_mm 393
    python shake.py term            raw serial terminal (type firmware commands)
    python shake.py live            menu + live web view of the carriage position
    python shake.py view [RUN.csv]  the web view WITHOUT an ESP32: preview the commanded
                                    motion (--pct P, --sine F A [C]) or replay a logged run

Options: --port /dev/cu.usbserial-XXXX (auto-detected if omitted)
         --live     open the live web view with any command, e.g.  shake.py --live run 100

Coordinates: x along the rail in mm, 0 = motor-end rail end. The motor is on
the LEFT, the idler on the RIGHT, and + always means RIGHT (toward the idler).
"""

import argparse
import sys
import time
import webbrowser

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    sys.exit("pyserial is missing:  pip install -r requirements.txt")

from live_view import LiveView, NullView

# Run as a script this file is __main__: the lazily imported modules below must
# get this copy from their "from shake import ...", or their TableError would be
# a different class that main() doesn't catch.
sys.modules.setdefault("shake", sys.modules[__name__])

BAUD = 460800  # CH340 on macOS garbles 921600
DIRTEST_MM = 20.0
DIRTEST_SPEED = 10.0  # mm/s, slow enough to see clearly
# USB-serial chips found on ESP32 DevKit boards: CP210x, CH340/CH9102, FTDI.
ESP_USB_VIDS = {0x10C4, 0x1A86, 0x0403}
LIVE_POLL_S = 0.03  # 'status' poll period for the live view while the carriage moves


class TableError(Exception):
    pass


def parse_kv(line):
    """'OK en=1 pos_mm=3.0' -> {'en': '1', 'pos_mm': '3.0'}"""
    return dict(tok.split("=", 1) for tok in line.split()[1:] if "=" in tok)


class Table:
    def __init__(self, port):
        self.ser = serial.Serial()
        self.ser.port = port
        self.ser.baudrate = BAUD
        self.ser.timeout = 0.05
        # Don't reset the ESP32 on open (a reset loses the position reference).
        # The DevKit pulls EN low when RTS is asserted without DTR. Open with
        # both asserted (no reset), then release RTS first, then DTR. Setting
        # both False before open() resets: pyserial releases DTR first.
        self.ser.open()
        self.ser.rts = False
        self.ser.dtr = False
        self._buf = b""
        self.events = []  # EVT lines not consumed yet
        self.view = NullView()  # live web view, see live_view.py
        self._polls = 0  # 'status' polls sent for the view whose reply is still due
        self.last_speed = 0.0  # mm/s the firmware used for the last jog / move

    def close(self):
        self.ser.close()

    def _readline(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            nl = self._buf.find(b"\n")
            if nl >= 0:
                line, self._buf = self._buf[:nl], self._buf[nl + 1:]
                return line.decode(errors="replace").strip()
            if time.monotonic() > deadline:
                return None
            self._buf += self.ser.read(self.ser.in_waiting or 1)

    def _note_event(self, line):
        self.events = self.events[-50:] + [line]
        if line.startswith("EVT abort"):
            print(f"   !! firmware aborted motion: {parse_kv(line).get('reason')}"
                  " (motor disabled, position reference lost)")
        elif line.startswith("EVT ready"):
            print("   [ESP32 restarted: position reference lost]")

    def cmd(self, text, timeout=1.0):
        """Send one command, return its OK line, raise TableError on ERR."""
        self.ser.write((text + "\n").encode())
        deadline = time.monotonic() + timeout
        while True:
            line = self._readline(max(0.0, deadline - time.monotonic()))
            if line is None:
                raise TableError(f"no reply to '{text}'")
            if line.startswith("OK"):
                return line
            if line.startswith("ERR"):
                raise TableError(line[4:])
            if line.startswith("EVT"):
                self._note_event(line)
            # anything else is boot noise: ignore

    def connect(self):
        self.ser.reset_input_buffer()
        deadline = time.monotonic() + 4.0  # covers a reset-on-open + boot
        while time.monotonic() < deadline:
            try:
                return self.cmd("ping", timeout=0.5)
            except TableError:
                pass
        raise TableError("ESP32 does not answer 'ping' (wrong port, or firmware not flashed?)")

    def poll_position(self):
        """Ask for the position for the live view. The caller's read loop must pass
        every line to take_position(), so the reply is not mistaken for another one."""
        self.ser.write(b"status\n")
        self._polls += 1

    def take_position(self, line, t=None):
        """Feed the reply to a poll_position() to the view. False if line isn't one."""
        if not (self._polls and line.startswith("OK en=")):
            return False
        self._polls -= 1
        kv = parse_kv(line)
        self.view.point(float(kv["pos_mm"]), t, ref=kv["ref"] == "1")
        return True

    def finish_polls(self):
        """Read the replies still due, so the next cmd() gets its own reply."""
        deadline = time.monotonic() + 1.0
        while self._polls and time.monotonic() < deadline:
            line = self._readline(0.1)
            if line and not self.take_position(line) and line.startswith("EVT"):
                self._note_event(line)
        self._polls = 0

    def drain(self, quiet_time=0.0):
        """Process pending EVT lines without blocking (or for quiet_time s)."""
        while (line := self._readline(quiet_time)) is not None:
            if line.startswith("EVT"):
                self._note_event(line)

    def status(self):
        kv = parse_kv(self.cmd("status"))
        s = {
            "enabled": kv["en"] == "1",
            "referenced": kv["ref"] == "1",
            "running": kv["run"] == "1",
            "pos_mm": float(kv["pos_mm"]),
            "dir_inv": kv["dir_inv"] == "1",
        }
        self.view.point(s["pos_mm"], ref=s["referenced"])
        return s

    def config(self):
        kv = parse_kv(self.cmd("config"))
        return {k: (int(v) if k == "dir_inv" else float(v)) for k, v in kv.items()}

    def wait_done(self, timeout):
        """Wait for the current move to finish. Ctrl+C aborts it."""
        deadline = time.monotonic() + timeout
        next_poll = 0.0
        reason = "abort"
        try:
            while time.monotonic() < deadline:
                if self.view.active and time.monotonic() >= next_poll:
                    next_poll = time.monotonic() + LIVE_POLL_S
                    self.poll_position()
                line = self._readline(LIVE_POLL_S if self.view.active else 0.2)
                if line is None or self.take_position(line) or not line.startswith("EVT"):
                    continue
                self._note_event(line)
                if line.startswith("EVT done"):
                    pos = float(parse_kv(line)["pos_mm"])
                    self.view.point(pos)
                    reason = "done"
                    return pos
                if line.startswith("EVT abort"):
                    raise TableError("motion aborted")
        except KeyboardInterrupt:
            self.ser.write(b"abort\n")
            print("\n   Ctrl+C: motion aborted, motor disabled.")
            raise
        finally:
            self.finish_polls()
            self.view.end(reason)
        self.ser.write(b"abort\n")
        raise TableError("move timed out, aborted")

    def _move(self, command, dist_mm, speed):
        # Query before sending the move: a command sent mid-move could swallow
        # the "EVT done" that wait_done is looking for.
        cfg = self.config()
        self.view.begin("move", command, cfg)
        try:
            reply = self.cmd(command)
        except TableError:
            self.view.end("error")
            raise
        # The firmware limits the speed (more so before "setref"), so time the
        # move with the speed it reports, not the one asked for.
        self.last_speed = float(parse_kv(reply).get("speed", speed))
        return self.wait_done(abs(dist_mm) / self.last_speed
                              + 2 * self.last_speed / cfg["accel"] + 3.0)

    def jog(self, mm, speed=None):
        if speed is None:
            speed = self.config()["jog_speed"]
        if not speed > 0:
            raise TableError("velocity must be above 0 mm/s (the sign of the distance sets the direction)")
        return self._move(f"jog {mm:g} {speed:g}", mm, speed)

    def move_to(self, x_mm, speed=None):
        speed = speed or self.config()["move_speed"]
        dist = x_mm - self.status()["pos_mm"]
        return self._move(f"move {x_mm:g} {speed:g}", dist, speed)


# ---------------------------------------------------------------------------
# Port selection

def find_port(requested):
    if requested:
        return requested
    ports = [p for p in serial.tools.list_ports.comports()
             if p.vid in ESP_USB_VIDS
             or any(s in p.device for s in ("usbserial", "SLAB", "wchusbserial"))]
    if sys.platform == "darwin":  # use the call-out devices, not tty.*
        ports = [p for p in ports if p.device.startswith("/dev/cu.")]
    if not ports:
        all_ports = [p.device for p in serial.tools.list_ports.comports()]
        sys.exit("No ESP32 serial port found. Is the USB cable plugged in?\n"
                 f"Ports seen: {all_ports or 'none'}. Use --port to pick one.")
    if len(ports) == 1:
        return ports[0].device
    for i, p in enumerate(ports, 1):
        print(f"  {i}) {p.device}  {p.description}")
    while True:
        choice = input("Which port? ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(ports):
            return ports[int(choice) - 1].device


# ---------------------------------------------------------------------------
# Small console helpers

def banner(title):
    print(f"\n=== {title} " + "=" * max(0, 60 - len(title)))


def ask(prompt, choices):
    """choices: {'l': 'left', ...}; returns the key the user typed."""
    keys = "/".join(choices)
    while True:
        ans = input(f"{prompt} [{keys}] ").strip().lower()
        if ans in choices:
            return ans
        print("   Options: " + ", ".join(f"{k} = {v}" for k, v in choices.items()))


def confirm(prompt):
    return ask(prompt, {"y": "yes", "n": "no"}) == "y"


def print_status(t):
    s = t.status()
    ref = "yes" if s["referenced"] else "NO (positions are relative)"
    print(f"   position   x = {s['pos_mm']:.2f} mm   referenced: {ref}")
    print(f"   motor      {'ENABLED (holding)' if s['enabled'] else 'off (free)'}"
          f"   moving: {'yes' if s['running'] else 'no'}")
    print(f"   direction  dir_inv = {int(s['dir_inv'])}")


def print_config(t):
    for k, v in t.config().items():
        print(f"   {k:<11}= {v:g}")


def interactive_jog(t, prompt="jog mm [mm/s]> ", allow_free=False):
    """Read lines: "distance [velocity]" = jog, Enter = done, f = free motor.
    Without a velocity the jog_speed setting is used.
    Returns when the user presses Enter."""
    while True:
        t.drain()
        line = input(prompt).strip().lower()
        if line == "":
            return
        if allow_free and line == "f":
            t.cmd("disable")
            print("   Motor is free: you can slide the carriage by hand.")
            continue
        try:
            values = [float(v) for v in line.split()]
        except ValueError:
            values = []
        if len(values) not in (1, 2):
            print("   Type a distance in mm (+ = right, - = left), optionally followed by a velocity"
                  " in mm/s (e.g. -30 50)" + (", 'f' to free the motor" if allow_free else "")
                  + ", or press Enter when done.")
            continue
        mm = values[0]
        try:
            pos = t.jog(*values)
            print(f"   moved {mm:+g} mm at {t.last_speed:g} mm/s (x = {pos:.2f} mm)")
        except TableError as e:
            print(f"   {e}")


# ---------------------------------------------------------------------------
# Setup steps

def direction_test(t):
    banner("Direction test")
    print("The motor is at the LEFT end of the rail, the idler at the RIGHT end.")
    print("Goal: a + move must push the carriage RIGHT (toward the idler).\n")
    t.cmd("disable")
    print("The motor is off. Slide the carriage by hand to roughly the MIDDLE of")
    print(f"the rail (at least {DIRTEST_MM + 20:.0f} mm free on both sides). Keep hands clear after that.")
    input("Press Enter when ready... ")

    while True:
        print(f"\n   Moving the carriage {DIRTEST_MM:g} mm in the + direction...")
        t.jog(DIRTEST_MM, DIRTEST_SPEED)
        ans = ask("Which way did the carriage move? (l = left toward motor, r = right toward idler,"
                  " n = did not move, ? = repeat)", {"l": "left", "r": "right", "n": "no movement", "?": "repeat"})
        if ans == "n":
            print("   No movement. Check: E-stop released, 24 V on the driver capacitor,")
            print("   DRV8825 orientation, Vref = 0.8 V, motor coil pairs, belt on the pulley.")
            if not confirm("Try again?"):
                raise TableError("direction test cancelled")
            continue

        t.jog(-DIRTEST_MM, DIRTEST_SPEED)  # back to where it started
        if ans == "?":
            continue
        if ans == "l":
            inv = 0 if t.config()["dir_inv"] else 1
            t.cmd(f"set dir_inv {inv}")
            print(f"   Direction flipped (dir_inv = {inv}), saved on the ESP32.")
        else:
            print("   Direction is already correct.")

        print("\n   Checking: moving + again, it should go RIGHT...")
        t.jog(DIRTEST_MM, DIRTEST_SPEED)
        ok = confirm("Did the carriage move RIGHT (toward the idler)?")
        t.jog(-DIRTEST_MM, DIRTEST_SPEED)
        if ok:
            print("   Direction test passed.")
            return
        print("   That doesn't match, let's run the test again.")


def reference_and_start(t):
    cfg = t.config()
    ref, start = cfg["ref_mm"], cfg["start_mm"]
    banner("Reference at the left end, then move to the start position")
    t.cmd("disable")
    print("The motor is off. Slide the carriage by hand all the way to the LEFT")
    print("(motor end), then back it off a little to leave a margin of about 10 mm,")
    print("so the plate is NOT touching the motor block or the motor-end stop.")
    print(f"This spot is taken as x = {ref:g} mm (carriage centre from the motor-end rail end).")
    print("\n   Enter = carriage is in place   mm [mm/s] = jog (+ right, - left)"
          "   f = free the motor again")

    interactive_jog(t, prompt="in place? > ", allow_free=True)

    t.cmd("setref")
    print(f"   Reference set: x = {ref:g} mm. Motor enabled and holding.")

    speed = cfg["move_speed"]
    print(f"\nNext: move RIGHT {start - ref:.1f} mm to the start position x = {start:g} mm"
          f" at {speed:g} mm/s.")
    print("There are no limit switches: watch the carriage, Ctrl+C (or the E-stop) stops it.")
    if not confirm("Path clear, hands off the table?"):
        print("   Not moved. The reference is kept; use 'Go to start' from the menu later.")
        return
    pos = t.move_to(start, speed)
    print(f"   At the start position: x = {pos:.2f} mm "
          f"({start - pos:+.2f} mm from target). Motor is holding.")


def full_setup(t):
    banner("Setup")
    cfg = t.config()
    print(f"   Left reference ref_mm = {cfg['ref_mm']:g} mm, start position start_mm = {cfg['start_mm']:g} mm")
    print("   (change them with:  python shake.py set ref_mm <mm>  /  set start_mm <mm>)")
    direction_test(t)
    reference_and_start(t)
    banner("Setup done")
    print_status(t)


def force_setref(t, mm=None):
    """Declare the carriage's current spot as x = mm (default: ref_mm), skipping
    Setup. The soft limits are only as right as this value."""
    t.cmd("setref" if mm is None else f"setref {mm:g}")
    print(f"   Reference forced: x = {t.status()['pos_mm']:.2f} mm. Motor enabled and holding.")


def setref_menu(t):
    ref = t.config()["ref_mm"]
    line = input(f"   Rail position of the carriage NOW, mm (Enter = ref_mm {ref:g}): ").strip()
    try:
        mm = float(line) if line else None
    except ValueError:
        print("   Not a number, reference unchanged.")
        return
    force_setref(t, mm)


def go_start(t):
    if not t.status()["referenced"]:
        print("   Not referenced yet: run Setup first.")
        return
    start = t.config()["start_mm"]
    if confirm(f"Move to the start position x = {start:g} mm?"):
        print(f"   x = {t.move_to(start):.2f} mm")


def run_log(t, pct=None, sine=None, yes=False):
    import log_run  # numpy: only needed for runs
    if pct is None and sine is None:
        line = input("   Amplitude in percent (Enter = 100, e.g. 25 for the first run): ").strip()
        pct = float(line) if line else 100.0
    log_run.run_and_log(t, argparse.Namespace(pct=pct or 100.0, sine=sine, yes=yes))


def sine_menu(t):
    line = input("   f_Hz amp_mm [cycles]  (e.g. 1 10 5): ").split()
    if len(line) in (2, 3):
        run_log(t, sine=[float(v) for v in line])


def raw_terminal(t):
    print("Raw terminal: type firmware commands (ping, status, config, set k v, jog mm mm/s,")
    print("move mm, start, setref, stop, abort, enable, disable, profile).")
    print("Use the menu for run/sine (the CLI follows them to the end).")
    print("Empty line to leave.")
    while True:
        t.drain(0.05)
        line = input("esp32> ").strip()
        if not line:
            return
        try:
            print("   " + t.cmd(line))
        except TableError as e:
            print(f"   ERR {e}")
        t.drain(0.2)
        for ev in t.events:
            print("   " + ev)
        t.events.clear()


def config_menu(t):
    print_config(t)
    print("   Type 'key value' to change (saved on the ESP32), Enter to go back.")
    while True:
        line = input("set> ").strip()
        if not line:
            return
        try:
            key, val = line.split()
            t.cmd(f"set {key} {val}")
            print_config(t)
        except ValueError:
            print("   Format: key value   e.g.  start_mm 393")
        except TableError as e:
            print(f"   {e}")


MENU = [
    ("1", "Setup (direction test -> left reference -> start position)", full_setup),
    ("2", "Direction test only", direction_test),
    ("3", "Jog (distance, velocity)", lambda t: (
        print("   distance [velocity]: mm (+ = right, - = left), mm/s. Enter to go back."),
        interactive_jog(t))),
    ("4", "Go to start position", go_start),
    ("5", "Status", print_status),
    ("6", "Config", config_menu),
    ("7", "Motor off (free the carriage)", lambda t: (t.cmd("disable"), print("   Motor off."))),
    ("8", "Raw terminal", raw_terminal),
    ("9", "Force set reference (carriage is here, no setup steps)", setref_menu),
    ("s", "Sine test + record", sine_menu),
    ("r", "RUN El Centro + record", run_log),
]


def menu(t):
    while True:
        banner("Shake table")
        for key, label, _ in MENU:
            print(f"  {key}  {label}")
        print("  q  Quit")
        choice = input("> ").strip().lower()
        if choice == "q":
            return
        for key, _, fn in MENU:
            if choice == key:
                try:
                    fn(t)
                except TableError as e:
                    print(f"   Error: {e}")
                except KeyboardInterrupt:
                    print("\n   (cancelled)")
                break


def start_live_view(t, http_port):
    """Serve the live view from this process (it owns the serial port) and open it."""
    t.view = LiveView(http_port)
    t.view.set_rail(t.config())
    t.status()  # current position
    print(f"Live view: {t.view.url}  (keep this program running; Ctrl+C or q stops it)")
    webbrowser.open(t.view.url)


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Shake table control CLI")
    ap.add_argument("--port", help="serial port (auto-detected if omitted)")
    sub = ap.add_subparsers(dest="command")
    ap.add_argument("--live", action="store_true", help="open the live web view of the carriage position")
    ap.add_argument("--http-port", type=int, default=8765, help="port of the live web view (default 8765)")
    for name in ("menu", "setup", "dirtest", "status", "config", "start", "off", "term", "live"):
        sub.add_parser(name)
    p = sub.add_parser("run")
    p.add_argument("pct", type=float, nargs="?", default=100.0)
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("sine")
    p.add_argument("values", type=float, nargs="+", metavar="F A [CYCLES]")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("jog")
    p.add_argument("mm", type=float, help="distance, + = right")
    p.add_argument("speed", type=float, nargs="?", help="mm/s (default: jog_speed)")
    p = sub.add_parser("setref", help="force the reference at the current carriage position")
    p.add_argument("mm", type=float, nargs="?", help="rail position now (default: ref_mm)")
    p = sub.add_parser("set")
    p.add_argument("key")
    p.add_argument("value")
    p = sub.add_parser("view", help="web view without an ESP32: commanded motion or a logged run")
    p.add_argument("run_csv", nargs="?", help="runs/<run>.csv to replay (default: the commanded motion)")
    p.add_argument("--pct", type=float, default=100.0, help="El Centro amplitude in percent")
    p.add_argument("--sine", type=float, nargs="+", metavar="X", help="preview a sine test: F_HZ AMP_MM [CYCLES]")
    p.add_argument("--start-mm", type=float, default=393.0, help="start position on the rail (default 393)")
    p.add_argument("--loop", action="store_true", help="repeat until Ctrl+C")
    args = ap.parse_args()

    if args.command == "view":  # no serial port at all
        import replay  # numpy: only needed here and for runs
        replay.main(args)
        return

    port = find_port(args.port)
    t = Table(port)
    try:
        print(f"Connected to {port}: {t.connect()[3:]}")
        t.drain(0.1)
        if args.live or args.command == "live":
            start_live_view(t, args.http_port)
        actions = {
            None: menu, "menu": menu, "live": menu, "setup": full_setup, "dirtest": direction_test,
            "status": print_status, "config": print_config, "start": go_start,
            "off": lambda t: t.cmd("disable"), "term": raw_terminal,
            "jog": lambda t: print(f"   x = {t.jog(args.mm, args.speed):.2f} mm"),
            "setref": lambda t: force_setref(t, args.mm),
            "set": lambda t: (t.cmd(f"set {args.key} {args.value}"), print_config(t)),
            "run": lambda t: run_log(t, pct=args.pct, yes=args.yes),
            "sine": lambda t: run_log(t, sine=args.values, yes=args.yes),
        }
        actions[args.command](t)
    except TableError as e:
        sys.exit(f"Error: {e}")
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        t.close()


if __name__ == "__main__":
    main()
