//* load_cell_stream.cpp — see load_cell_stream.h for the overview.
#include "load_cell_stream.h"

void LoadCellStream::begin() { chip_.begin(Pins::LOADCELL_DT, Pins::LOADCELL_SCK); }

void LoadCellStream::setStreaming(bool on) {
  streaming_ = on;
  streamStartUs_ = micros();
}

void LoadCellStream::poll() {
  if (!streaming_ || !chip_.ready()) return;
  //* Note the time and position first: reading the 24 bits takes about 75 us.
  uint32_t t = micros() - streamStartUs_;
  float pos = motor_.positionMm();
  int32_t raw = chip_.read();
  Serial.printf("LOAD t_us=%lu raw=%ld pos_mm=%.3f\n", (unsigned long)t, (long)raw, pos);
}
