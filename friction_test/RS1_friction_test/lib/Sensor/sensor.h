#ifndef SENSOR_H
#define SENSOR_H

#include <Arduino.h>
#include <Preferences.h>

class Sensor
{
private:
  byte _DOUT_pin;
  byte _CLK_pin;
  bool _checkReady();
  void _bangCLK();
  byte _readDOUT();

  float_t _gravity;

  int32_t _offset = 0;
  float_t _weight = 1; //* Value per newton of force

public:
  Sensor(byte DOUT_pin, byte CLK_pin, float_t gravity);
  void begin();
  float_t readRaw();
  float_t read();
  void tare(int8_t samples);
  void calibrate(int8_t samples, float_t mass);
  void saveValues(Preferences &prefs);
  void loadValues(Preferences &prefs);
};

#endif