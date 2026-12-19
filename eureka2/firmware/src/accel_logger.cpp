//* accel_logger.cpp — see accel_logger.h for the overview and the frame format.
#include "accel_logger.h"

//* Mailbox size in Batches. 48 x 4 ms = about 0.2 s of data can wait for the
//* serial port before batches start being dropped.
constexpr uint32_t MAILBOX_LENGTH = 48;

//* FreeRTOS task settings. Core 0 is free because WiFi/Bluetooth are off;
//* loop() runs on core 1. Priority 3 is below the playback task (5), so step
//* timing always wins over logging.
constexpr uint32_t TASK_STACK_BYTES = 4096;
constexpr int TASK_PRIORITY = 3;
constexpr int TASK_CORE = 0;

void AccelLogger::begin() {
  busMutex_ = xSemaphoreCreateMutex();
  mailbox_ = xQueueCreate(MAILBOX_LENGTH, sizeof(Batch));
  sensorOk_ = sensor_.begin(Pins::ACCEL_SCK, Pins::ACCEL_MISO, Pins::ACCEL_MOSI,
                            Pins::ACCEL_CS, SENSOR_RATE_CODE);
  xTaskCreatePinnedToCore(taskEntry, "adxl", TASK_STACK_BYTES, this,
                          TASK_PRIORITY, nullptr, TASK_CORE);
}

void AccelLogger::lockBus() { xSemaphoreTake(busMutex_, portMAX_DELAY); }

void AccelLogger::unlockBus() { xSemaphoreGive(busMutex_); }

void AccelLogger::clearSensorFifo() {
  if (sensorOk_) sensor_.restartFifo();
}

void AccelLogger::startLogging(uint32_t t0Us, int32_t baseSteps) {
  t0Us_ = t0Us;
  baseSteps_ = baseSteps;
  nextSeq_ = 0;
  dropped_ = overruns_ = samples_ = 0;
  logging_ = sensorOk_;
}

void AccelLogger::stopLogging() {
  //* Taking the lock waits for a FIFO read that may be in progress, so no
  //* half-made batch is left behind.
  lockBus();
  logging_ = false;
  unlockBus();
  //* Send whatever is still in the mailbox, even if the serial port has to
  //* block for a moment: the run is over, nothing is time-critical now.
  while (xQueueReceive(mailbox_, &sendBatch_, 0) == pdTRUE) sendFrame(sendBatch_);
}

void AccelLogger::pumpFrames() {
  //* Only send when a whole frame fits in the serial transmit buffer, so
  //* Serial.write() never waits and loop() stays responsive.
  while (Serial.availableForWrite() >= (int)sizeof(Batch) + 6 &&
         xQueueReceive(mailbox_, &sendBatch_, 0) == pdTRUE)
    sendFrame(sendBatch_);
}

void AccelLogger::taskEntry(void *self) {
  static_cast<AccelLogger *>(self)->runTask();
}

void AccelLogger::runTask() {
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(POLL_INTERVAL_MS));  //* sleep; other tasks run
    if (!logging_) continue;
    lockBus();
    //* Check again: stopLogging() may have run while we waited for the lock.
    if (logging_) {
      taskBatch_.tUs = micros() - t0Us_;
      taskBatch_.posSteps = motor_.positionSteps() - baseSteps_;
      bool overrun;
      taskBatch_.n = sensor_.drain(taskBatch_.xyz, Adxl345::FIFO_DEPTH, &overrun);
      taskBatch_.flags = overrun ? 1 : 0;
      taskBatch_.seq = nextSeq_++;
      if (overrun) overruns_++;
      samples_ += taskBatch_.n;
      //* Timeout 0: if the mailbox is full, drop this batch rather than wait.
      if (xQueueSend(mailbox_, &taskBatch_, 0) != pdTRUE) dropped_++;
    }
    unlockBus();
  }
}

void AccelLogger::sendFrame(const Batch &b) {
  //* Layout: 5 header bytes, 12 fixed payload bytes, the samples, 1 checksum.
  uint8_t buf[5 + 12 + sizeof(b.xyz) + 1];
  uint16_t payloadLen = 12 + 6 * b.n;  //* 6 bytes per sample (3 x int16)

  //* Header: sync marker, type, payload length (little-endian).
  buf[0] = 0xA5;
  buf[1] = 0x5A;
  buf[2] = FRAME_TYPE_ACC;
  buf[3] = payloadLen & 0xFF;
  buf[4] = payloadLen >> 8;

  //* Payload. The ESP32 is little-endian, so memcpy writes the bytes in the
  //* order the frame format asks for.
  memcpy(buf + 5, &b.tUs, 4);
  memcpy(buf + 9, &b.posSteps, 4);
  memcpy(buf + 13, &b.seq, 2);
  buf[15] = b.n;
  buf[16] = b.flags;
  memcpy(buf + 17, b.xyz, 6 * b.n);

  //* Checksum: XOR of every payload byte.
  uint8_t checksum = 0;
  for (uint16_t k = 0; k < payloadLen; k++) checksum ^= buf[5 + k];
  buf[5 + payloadLen] = checksum;

  Serial.write(buf, 6 + payloadLen);
}

AccelLogger::ReadResult AccelLogger::readAverage(float averageG[3],
                                                 uint8_t &sampleCount) {
  if (logging_) return ReadResult::BusyLogging;

  //* Raw readings, 3 per sample. Static: too big to put on loop()'s stack.
  static int16_t xyz[3 * Adxl345::FIFO_DEPTH];

  lockBus();
  //* The sensor may have been unplugged at boot: try to find it again.
  if (!sensorOk_)
    sensorOk_ = sensor_.begin(Pins::ACCEL_SCK, Pins::ACCEL_MISO, Pins::ACCEL_MOSI,
                              Pins::ACCEL_CS, SENSOR_RATE_CODE);
  if (!sensorOk_) {
    unlockBus();
    return ReadResult::SensorNotFound;
  }
  sensor_.restartFifo();  //* empty the FIFO ...
  delay(25);              //* ... let it collect fresh samples ...
  bool overrun;
  sampleCount = sensor_.drain(xyz, Adxl345::FIFO_DEPTH, &overrun);  //* ... read them
  unlockBus();

  float sum[3] = {0, 0, 0};
  for (uint8_t k = 0; k < sampleCount; k++)
    for (uint8_t axis = 0; axis < 3; axis++) sum[axis] += xyz[3 * k + axis];
  //* Average = sum / count, and each count is G_PER_LSB g.
  float gPerSum = sampleCount ? Adxl345::G_PER_LSB / sampleCount : 0;
  for (uint8_t axis = 0; axis < 3; axis++) averageG[axis] = sum[axis] * gPerSum;
  return ReadResult::Ok;
}
