//* ============================================================================
//* load_cell_stream.h — streams load-cell readings to the laptop ("hx 1").
//*
//* A load cell is a metal bar with strain gauges glued on; its output voltage
//* is tiny and proportional to the force on it. The HX711 chip amplifies and
//* digitises that voltage into a signed 24-bit number ("raw counts"). The chip
//* measures continuously at 10 or 80 conversions per second (set by its RATE
//* pin) and pulls its DT pin LOW whenever a new conversion is ready.
//*
//* This firmware does NOT convert counts to grams. It only sends the raw
//* counts; the laptop (cli/friction.py) subtracts the offset and divides by the
//* scale stored in Settings ("hx_offset", "hx_scale").
//*
//* While streaming, one text line is sent per conversion:
//*
//*   LOAD t_us=<microseconds since "hx 1"> raw=<counts> pos_mm=<rail position>
//*
//* Note on timing: each conversion is an AVERAGE over the time before t_us,
//* so a sudden change of force shows up late. It takes about 4 conversions to
//* settle: 400 ms at 10 Hz, 50 ms at 80 Hz.
//*
//* The stream is switched off when a playback starts, so the serial link and
//* loop() are free for the accelerometer data during the run.
//* ============================================================================
#pragma once
#include <Arduino.h>

#include "hx711.h"
#include "motor.h"

class LoadCellStream {
 public:
  explicit LoadCellStream(Motor &motor) : motor_(motor) {}

  //* Configure the two HX711 pins. Works even with no HX711 connected.
  void begin();

  //* Switch the stream on or off. Switching on restarts the t_us clock at 0.
  void setStreaming(bool on);
  bool isStreaming() const { return streaming_; }

  //* Call from loop(): if streaming and a conversion is ready, read it and
  //* send one LOAD line. Returns immediately otherwise.
  void poll();

 private:
  Motor &motor_;
  Hx711 chip_;
  bool streaming_ = false;
  uint32_t streamStartUs_ = 0;  //* micros() when the stream was switched on
};
