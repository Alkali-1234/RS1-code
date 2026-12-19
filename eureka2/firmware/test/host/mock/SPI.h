#pragma once
#include <cstdint>
#define MSBFIRST 1
#define SPI_MODE3 3
struct SPISettings { SPISettings(uint32_t, uint8_t, uint8_t) {} };
struct SPIClass {
  void begin(int, int, int, int) {}
  void beginTransaction(const SPISettings &) {}
  void endTransaction() {}
  uint8_t transfer(uint8_t) { return 0; }  // no ADXL345 on the host
};
extern SPIClass SPI;
