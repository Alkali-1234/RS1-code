#include <Arduino.h>
#include <sensor.h>
#include <Preferences.h>

Sensor::Sensor(byte DOUT_pin, byte CLK_pin, float_t gravity) {
  _DOUT_pin = DOUT_pin;
  _CLK_pin = CLK_pin;
  _gravity = gravity;
};

bool Sensor::_checkReady() {
  if (digitalRead(_DOUT_pin) == LOW) {
    return true;
  }
  return false;
}

void Sensor::_bangCLK() {
  digitalWrite(_CLK_pin, HIGH);
  delayMicroseconds(1);
  digitalWrite(_CLK_pin, LOW);
  delayMicroseconds(1);
}

byte Sensor::_readDOUT() {
  return digitalRead(_DOUT_pin);
}

float_t Sensor::readRaw() {
  while (_checkReady() == false) {
    delayMicroseconds(1);
  }
  uint32_t res = 0b0;
  
  uint8_t AMOUNT = 24; //* 24 bits
  noInterrupts();
  while (AMOUNT--) {
    _bangCLK();
    res <<= 1;
    res |= (_readDOUT() & 0x01); // Ensure only 1 bit is read
  }
  _bangCLK();
  interrupts();
  if (res & 0x800000) res |= 0xFF000000;
  return static_cast<int32_t>(res);
}

float_t Sensor::read() {
  while (_checkReady() == false) {
    delayMicroseconds(1);
  }
  uint32_t res = 0b0;
  
  uint8_t AMOUNT = 24; //* 24 bits
  noInterrupts();
  while (AMOUNT--) {
    _bangCLK();
    res <<= 1;
    res |= (_readDOUT() & 0x01); // Ensure only 1 bit is read
  }
  _bangCLK();
  interrupts();
  if (res & 0x800000) res |= 0xFF000000;
  int32_t resCast = static_cast<int32_t>(res);
  float_t ret_ = (resCast  + _offset) / _weight;
  return ret_;
}

void Sensor::tare(int8_t samples)
{
  int32_t sum = 0;
  for (int8_t i = 0; i < samples; i++)
  {
    sum += readRaw();
  }
  _offset = -(sum/samples);
}

void Sensor::calibrate(int8_t samples, float_t mass)
{
  float_t sum = 0;
  for (int8_t i = 0; i < samples; i++)
  {
    sum+= readRaw() + _offset;
  }
  _weight = (sum/static_cast<float_t>(samples))/(mass * _gravity);
}

void Sensor::begin() {
  pinMode(_DOUT_pin, INPUT);
  pinMode(_CLK_pin, OUTPUT);
  digitalWrite(_CLK_pin, LOW);
}

void Sensor::saveValues(Preferences &pref) {
  Serial.printf("Saving: Weight -> %.3f Offset -> %.3f", _weight, _offset);
  pref.putFloat("weight", _weight);
  pref.putFloat("offset", _offset);
}

void Sensor::loadValues(Preferences &pref) {
  if (pref.isKey("weight")) {
    _weight = pref.getFloat("weight");
  }
  if (pref.isKey("offset")) {
    _offset = pref.getFloat("offset");
  }
}