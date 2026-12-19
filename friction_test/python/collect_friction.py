import serial
import numpy as np
import datetime as dt

data = []

with serial.Serial(port="/dev/cu.usbserial-0001", baudrate=115200, timeout=1) as ser:
  while True:
    line = ser.readline().decode().strip()
    print(f"Recieved: {0}", line)
    data.append(int(line.split(" N")[0]))

dt_ = dt.date.isoformat() + dt.time.isoformat(timespec="seconds")
np.save(f"runs/{dt_}.npy", data)
