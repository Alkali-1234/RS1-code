from __future__ import annotations
import threading, queue, time, datetime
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
TABLE_PORT = "" #TODO: check port]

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


load_port = serial.Serial(HX711_PORT, 115200, timeout=0.5)
table_port = serial.Serial(TABLE_PORT, 115200, timeout=0.5) if TABLE_PORT else None

load_q: queue.Queue[Line] = queue.Queue()
table_q: queue.Queue[Line] = queue.Queue()
stop = threading.Event()
threading.Thread(target=reader, args=(load_port, load_q, stop), daemon=True).start()
if table_port is not None:
    threading.Thread(target=reader, args=(table_port, table_q, stop), daemon=True).start()

loads: list[LoadSample] = []
events: list[Line] = []

try:
    while True:
        while not load_q.empty():
            sample = parse_load(load_q.get())
            if sample is not None:
                loads.append(sample)
        while not table_q.empty():
            events.append(table_q.get())
        time.sleep(0.005)
except KeyboardInterrupt:
    stop.set()

starts: list[float] = [e.t for e in events if e.text.startswith("OK target_mm=")]
ends: list[float] = [e.t for e in events if e.text.startswith("EVT done")]

runs_dir = Path(__file__).resolve().parent / "runs"
runs_dir.mkdir(exist_ok=True)

np.savez(
    runs_dir / f"{datetime.datetime.now().strftime('%Y-%m-%dT%H-%M-%S')}.npz",
    load_t=np.array([s.t for s in loads], dtype=np.float64),
    load_n=np.array([s.newtons for s in loads], dtype=np.float64),
    start_t=np.array(starts, dtype=np.float64),
    end_t=np.array(ends, dtype=np.float64),
)