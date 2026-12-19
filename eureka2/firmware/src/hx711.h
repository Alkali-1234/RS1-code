// HX711 24-bit load-cell ADC, bit-banged on two GPIOs. Channel A, gain 128.
// The chip free-runs at 10 or 80 Hz (its RATE pin) and pulls DT low when a
// conversion is ready. Holding SCK high for more than 60 us powers it down, so
// interrupts are off during each high phase only: about 1 us per bit, which
// leaves the stepper ISR alone (SCK low has no time limit).
#pragma once
#include <Arduino.h>

class Hx711 {
 public:
  void begin(uint8_t dt, uint8_t sck) {
    dt_ = dt;
    sck_ = sck;
    pinMode(dt_, INPUT_PULLUP);  // no module wired: reads "not ready"
    pinMode(sck_, OUTPUT);
    digitalWrite(sck_, LOW);
  }

  bool ready() const { return digitalRead(dt_) == LOW; }

  // Call only when ready(). 24 data bits MSB first, then a 25th pulse that
  // selects channel A / gain 128 for the next conversion. Takes about 75 us.
  int32_t read() {
    uint32_t v = 0;
    for (uint8_t i = 0; i < 25; i++) {
      portENTER_CRITICAL(&mux_);
      digitalWrite(sck_, HIGH);
      delayMicroseconds(1);
      uint32_t bit = digitalRead(dt_);
      digitalWrite(sck_, LOW);
      portEXIT_CRITICAL(&mux_);
      delayMicroseconds(1);
      if (i < 24) v = (v << 1) | bit;
    }
    return (int32_t)(v << 8) >> 8;  // sign-extend from 24 bits
  }

 private:
  uint8_t dt_ = 0, sck_ = 0;
  portMUX_TYPE mux_ = portMUX_INITIALIZER_UNLOCKED;
};
