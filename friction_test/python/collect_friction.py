"""Drag the shake table at constant velocity and log the load cell.

Usage: python collect_friction.py DISTANCE VELOCITY [--suffix S] [--table-port P] [--load-port P]
       e.g. python collect_friction.py -150 20 --suffix dry    (mm, + = right; mm/s)

Set up the table first (shake.py setup, jog to where the drag starts), then
quit shake.py: only one program can use the table's port at a time.
Ctrl+C once = stop the table, twice = abort (motor off). The run is saved to
runs/<timestamp>_<speed>mms[_<suffix>].npz, plot it with view_file.py. After saving, you are asked
whether to move the table back to where it was before the drag.
"""
from __future__ import annotations
import argparse, sys, threading, queue, time, datetime
from pathlib import Path
from typing import NamedTuple
import numpy as np
import serial


class Line(NamedTuple):
    t: float      # time.monotonic() when the line arrived
    text: str


class LoadSample(NamedTuple):
    t: float
    newtons: float

HX711_PORT = "/dev/cu.usbserial-0001"
TABLE_PORT = "/dev/cu.usbserial-7"  # as in eureka2/firmware/platformio.ini
HX711_BAUD = 115200
TABLE_BAUD = 460800
REST_S = 5.0  # logged at rest before and after the drag

def reader(port: serial.Serial, out_q: queue.Queue[Line], stop: threading.Event) -> None:
    port.reset_input_buffer()
    while not stop.is_set():
        raw: bytes = port.readline()
        if not raw:
            continue
        out_q.put(Line(time.monotonic(), raw.decode(errors="ignore").strip()))


def parse_load(line: Line) -> LoadSample | None:
    try:
        return LoadSample(line.t, float(line.text.split(" N")[0]))
    except ValueError:
        return None   # boot text like HK711


def open_table(name: str) -> serial.Serial:
    """Open without resetting the ESP32: a reset loses the position reference."""
    port = serial.Serial()
    port.port, port.baudrate, port.timeout = name, TABLE_BAUD, 0.5
    port.open()
    port.rts = False  # this order matters, see Table in eureka2/cli/shake.py
    port.dtr = False
    return port


ap = argparse.ArgumentParser(description="Drag the table and log the load cell")
ap.add_argument("distance", type=float, help="mm, + = right")
ap.add_argument("velocity", type=float, help="mm/s")
ap.add_argument("--suffix", default="", help="label added to the file name")
ap.add_argument("--table-port", default=TABLE_PORT)
ap.add_argument("--load-port", default=HX711_PORT)
args = ap.parse_args()
if not args.velocity > 0 or args.distance == 0:
    ap.error("velocity must be above 0 and distance must not be 0")
if "/" in args.suffix or "\\" in args.suffix:
    ap.error("suffix must not contain slashes")

table_port = open_table(args.table_port)
load_port = serial.Serial(args.load_port, HX711_BAUD, timeout=0.5)

load_q: queue.Queue[Line] = queue.Queue()
table_q: queue.Queue[Line] = queue.Queue()
stop = threading.Event()
threading.Thread(target=reader, args=(load_port, load_q, stop), daemon=True).start()
threading.Thread(target=reader, args=(table_port, table_q, stop), daemon=True).start()

loads: list[LoadSample] = []
events: list[Line] = []
origin_mm: float | None = None  # table position before the drag
drag_speed: float | None = None  # mm/s the firmware used for the drag


def send(command: str) -> None:
    table_port.write((command + "\n").encode())


def poll() -> list[Line]:
    """Collect the load samples, return the new lines from the table."""
    time.sleep(0.005)
    while not load_q.empty():
        sample = parse_load(load_q.get())
        if sample is not None:
            loads.append(sample)
    new: list[Line] = []
    while not table_q.empty():
        new.append(table_q.get())
    events.extend(new)
    return new


def wait_table(prefix: str, timeout: float) -> Line | None:
    """Log until the table sends a line starting with prefix. None on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for line in poll():
            if line.text.startswith(("ERR", "EVT abort")):
                sys.exit(f"table: {line.text}")
            if line.text.startswith(prefix):
                return line
    return None


def log_for(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        poll()


def position_mm() -> float:
    send("status")
    reply = wait_table("OK en=", 2.0)
    if reply is None:
        sys.exit("the table did not report its position")
    return float(reply.text.split("pos_mm=")[1].split()[0])


def save() -> None:
    starts: list[float] = [e.t for e in events if e.text.startswith("OK target_mm=")]
    ends: list[float] = [e.t for e in events if e.text.startswith("EVT done")]

    runs_dir = Path(__file__).resolve().parent / "runs"
    runs_dir.mkdir(exist_ok=True)
    name = datetime.datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    if drag_speed is not None:
        name += f"_{drag_speed:g}mms"
    if args.suffix:
        name += f"_{args.suffix}"
    path = runs_dir / f"{name}.npz"
    np.savez(
        path,
        load_t=np.array([s.t for s in loads], dtype=np.float64),
        load_n=np.array([s.newtons for s in loads], dtype=np.float64),
        start_t=np.array(starts, dtype=np.float64),
        end_t=np.array(ends, dtype=np.float64),
        speed_mm_s=np.float64(np.nan if drag_speed is None else drag_speed),
        suffix=np.str_(args.suffix),
    )
    print(f"saved {path} ({len(loads)} load samples)")


def drag() -> None:
    global origin_mm, drag_speed
    for _ in range(8):
        send("ping")
        if wait_table("OK pong", 0.5):
            break
    else:
        sys.exit(f"the table does not answer on {args.table_port}")

    # Opening the load cell's port can restart its board: wait for readings.
    deadline = time.monotonic() + 10
    while not loads:
        if time.monotonic() > deadline:
            sys.exit(f"no load readings on {args.load_port}")
        poll()
    origin_mm = position_mm()
    print(f"recording {REST_S:g} s at rest ...")
    log_for(REST_S)

    send(f"jog {args.distance:g} {args.velocity:g}")
    reply = wait_table("OK target_mm=", 2.0)
    if reply is None:
        send("abort")
        sys.exit("the table did not accept the jog; sent abort")
    drag_speed = float(reply.text.split("speed=")[1])  # the firmware may cap it
    print(f"dragging {args.distance:+g} mm at {drag_speed:g} mm/s ...")
    if wait_table("EVT done", abs(args.distance) / drag_speed + 10) is None:
        send("abort")
        sys.exit("the move did not finish in time; sent abort")
    print(f"recording {REST_S:g} s at rest ...")
    log_for(REST_S)


def return_to_origin() -> None:
    """Ask, then jog back to the position from before the drag."""
    if origin_mm is None:
        return   # stopped before the drag started
    distance = origin_mm - position_mm()
    if abs(distance) < 0.01:
        return
    try:
        answer = input(f"move the table back {distance:+.2f} mm to where it started? [y/N] ")
    except (KeyboardInterrupt, EOFError):
        print()
        return
    if answer.strip().lower() not in ("y", "yes"):
        return
    try:
        send(f"jog {distance:.3f} {args.velocity:g}")
        reply = wait_table("OK target_mm=", 2.0)
        if reply is None:
            send("abort")
            sys.exit("the table did not accept the jog; sent abort")
        speed = float(reply.text.split("speed=")[1])
        print("returning ... (Ctrl+C = stop)")
        if wait_table("EVT done", abs(distance) / speed + 10) is None:
            send("abort")
            sys.exit("the move did not finish in time; sent abort")
        print("table is back at its starting position")
    except KeyboardInterrupt:
        send("stop")
        print("\nstopping the table")


aborted = False


try:
    drag()
except KeyboardInterrupt:
    send("stop")
    print("\nstopping the table (Ctrl+C again = abort)")
    try:
        log_for(REST_S)
    except KeyboardInterrupt:
        send("abort")
        aborted = True
        print("aborted: motor off")
finally:
    if loads:
        save()

# Only reached if the table is healthy: errors exit above, and after an abort
# the motor is off, so its position can no longer be trusted.
if not aborted:
    return_to_origin()
stop.set()
