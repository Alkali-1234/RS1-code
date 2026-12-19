// Minimal ADXL345 (GY-291) driver: 4-wire SPI, FIFO in stream mode.
//
// Full resolution, +/-4 g: 3.9 mg/LSB (256 LSB/g nominal), right-justified,
// little-endian int16 per axis. The FIFO holds 32 samples, so at 1600 Hz it
// must be drained at least every 20 ms.

#pragma once
#include <Arduino.h>
#include <SPI.h>

class Adxl345 {
 public:
  static constexpr uint8_t DEVID_VALUE = 0xE5;
  static constexpr uint8_t FIFO_DEPTH = 33;  // 32 in the FIFO + the output registers
  static constexpr float G_PER_LSB = 0.0039f;

  // BW_RATE codes: 0x0D = 800 Hz, 0x0E = 1600 Hz, 0x0F = 3200 Hz.
  bool begin(uint8_t sck, uint8_t miso, uint8_t mosi, uint8_t cs,
             uint8_t rateCode = 0x0E) {
    cs_ = cs;
    pinMode(cs_, OUTPUT);
    digitalWrite(cs_, HIGH);
    SPI.begin(sck, miso, mosi, cs);
    devid_ = read8(REG_DEVID);
    if (devid_ != DEVID_VALUE) return false;
    write8(REG_POWER_CTL, 0x00);    // standby while configuring
    write8(REG_DATA_FORMAT, 0x09);  // FULL_RES | +/-4 g, 4-wire SPI
    write8(REG_BW_RATE, rateCode);
    write8(REG_INT_ENABLE, 0x00);
    restartFifo();
    write8(REG_POWER_CTL, 0x08);    // measure
    return true;
  }

  uint8_t devid() const { return devid_; }

  // Empty the FIFO (bypass, then stream mode again).
  void restartFifo() {
    write8(REG_FIFO_CTL, 0x00);
    write8(REG_FIFO_CTL, 0x80 | 16);  // stream mode, watermark 16 (unused)
    read8(REG_INT_SOURCE);            // clear a stale overrun flag
  }

  // Read every sample waiting in the FIFO into xyz (3 int16 per sample).
  // Returns the number of samples; *overrun is set if samples were lost.
  uint8_t drain(int16_t *xyz, uint8_t maxSamples, bool *overrun) {
    *overrun = read8(REG_INT_SOURCE) & 0x01;
    uint8_t n = read8(REG_FIFO_STATUS) & 0x3F;
    if (n > maxSamples) n = maxSamples;
    for (uint8_t k = 0; k < n; k++) {
      readSample(xyz + 3 * k);
      delayMicroseconds(5);  // datasheet: >= 5 us between FIFO reads
    }
    return n;
  }

 private:
  static constexpr uint8_t REG_DEVID = 0x00;
  static constexpr uint8_t REG_BW_RATE = 0x2C;
  static constexpr uint8_t REG_POWER_CTL = 0x2D;
  static constexpr uint8_t REG_INT_ENABLE = 0x2E;
  static constexpr uint8_t REG_INT_SOURCE = 0x30;
  static constexpr uint8_t REG_DATA_FORMAT = 0x31;
  static constexpr uint8_t REG_DATAX0 = 0x32;
  static constexpr uint8_t REG_FIFO_CTL = 0x38;
  static constexpr uint8_t REG_FIFO_STATUS = 0x39;

  // 5 MHz max, CPOL = 1, CPHA = 1.
  const SPISettings spi_{5000000, MSBFIRST, SPI_MODE3};
  uint8_t cs_ = 5;
  uint8_t devid_ = 0;

  void write8(uint8_t reg, uint8_t val) {
    SPI.beginTransaction(spi_);
    digitalWrite(cs_, LOW);
    SPI.transfer(reg & 0x3F);
    SPI.transfer(val);
    digitalWrite(cs_, HIGH);
    SPI.endTransaction();
  }

  uint8_t read8(uint8_t reg) {
    SPI.beginTransaction(spi_);
    digitalWrite(cs_, LOW);
    SPI.transfer(0x80 | (reg & 0x3F));
    uint8_t v = SPI.transfer(0x00);
    digitalWrite(cs_, HIGH);
    SPI.endTransaction();
    return v;
  }

  // One 6-byte multi-byte read pops one FIFO entry.
  void readSample(int16_t *out) {
    uint8_t b[6];
    SPI.beginTransaction(spi_);
    digitalWrite(cs_, LOW);
    SPI.transfer(0x80 | 0x40 | REG_DATAX0);
    for (uint8_t i = 0; i < 6; i++) b[i] = SPI.transfer(0x00);
    digitalWrite(cs_, HIGH);
    SPI.endTransaction();
    for (uint8_t i = 0; i < 3; i++)
      out[i] = (int16_t)((uint16_t)b[2 * i] | ((uint16_t)b[2 * i + 1] << 8));
  }
};
