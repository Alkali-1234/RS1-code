//* ============================================================================
//* accel_logger.h — records the deck's acceleration during a run and streams
//* it to the laptop.
//*
//* The ADXL345 accelerometer is bolted under the deck. It measures 1600 times
//* per second and keeps up to 32 measurements in its own buffer, a "FIFO"
//* (first in, first out). At 1600 Hz that buffer is full after 20 ms, so it
//* must be emptied more often than that or measurements are lost (an
//* "overrun").
//*
//* How the data flows:
//*
//*   1. A background task (a FreeRTOS thread, see runTask) wakes every 4 ms
//*      during a run, reads everything waiting in the sensor's FIFO (about 6
//*      samples) and notes the time and the motor position at that moment.
//*      That bundle is a Batch.
//*   2. The Batch goes into a FreeRTOS queue (a thread-safe mailbox).
//*   3. loop() calls pumpFrames(), which takes Batches out of the queue and
//*      writes them to the USB serial port as binary "frames" (format below),
//*      but only when the serial transmit buffer has room, so the text replies
//*      to commands are never blocked for long.
//*
//* The sensor is reached over the SPI bus from two places: the task above,
//* and loop() (the "adxl" command and the start of a run). A mutex (a lock
//* that only one thread can hold at a time) makes sure only one of them talks
//* to the sensor at once.
//*
//* Binary frame sent for each Batch (all numbers little-endian):
//*
//*   A5 5A | type u8 (= 0x01, ACC) | len u16 | payload (len bytes) | xor8
//*
//*   payload = t_us u32 | pos_usteps i32 | seq u16 | n u8 | flags u8
//*             | n x (x i16, y i16, z i16)
//*
//*   t_us        microseconds since the playback started, read just before the
//*               FIFO was emptied (the LAST sample is the newest one)
//*   pos_usteps  motor position at the same moment, microsteps rel. to start
//*   seq         batch counter, 0, 1, 2, ... (a gap = a lost batch)
//*   n           number of samples in this batch
//*   flags       bit 0 set = the sensor's FIFO overflowed before this batch
//*   x, y, z     raw readings, 3.9 mg per count (+-4 g range, full resolution)
//*   xor8        all payload bytes XOR-ed together, to detect corruption
//*
//* The laptop side (cli/log_run.py) finds frames by the A5 5A marker, so
//* frames and text lines ("OK ...", "EVT ...") can be mixed on one link.
//* ============================================================================
#pragma once
#include <Arduino.h>

#include "adxl345.h"
#include "motor.h"

class AccelLogger {
 public:
  //* ADXL345 output data rate. Code 0x0E in its BW_RATE register = 1600 Hz.
  static constexpr uint8_t SENSOR_RATE_CODE = 0x0E;
  static constexpr uint16_t SENSOR_RATE_HZ = 1600;

  //* How often the task empties the FIFO. 4 ms = about 6 samples per batch,
  //* comfortably inside the 20 ms the FIFO can hold.
  static constexpr uint32_t POLL_INTERVAL_MS = 4;

  //* Frame type byte for acceleration frames.
  static constexpr uint8_t FRAME_TYPE_ACC = 0x01;

  //* Result of readAverage().
  enum class ReadResult : uint8_t { Ok, BusyLogging, SensorNotFound };

  explicit AccelLogger(Motor &motor) : motor_(motor) {}

  //* ---- Start-up ----------------------------------------------------------

  //* Create the lock and the mailbox, look for the sensor, start the task.
  //* A missing sensor is not fatal: the table still moves, just without a log.
  void begin();

  //* true if the sensor answered with the right ID (0xE5).
  bool isSensorOk() const { return sensorOk_; }
  //* The ID the sensor last answered with (0xE5 if present).
  uint8_t sensorDeviceId() const { return sensor_.devid(); }

  //* ---- Used by Playback to start/stop a recording -----------------------
  //* The run start must be in sync with the start of the log, so Playback
  //* does this, in this order:
  //*   lockBus(); clearSensorFifo(); <start the motor>; startLogging(); unlockBus();

  void lockBus();
  void unlockBus();

  //* Throw away old samples in the sensor FIFO (bus must be locked).
  void clearSensorFifo();

  //* Start recording. t0Us = micros() at the playback start; baseSteps = motor
  //* position at the start (positions in the log are relative to it).
  //* Does nothing if there is no sensor. Call with the bus locked.
  void startLogging(uint32_t t0Us, int32_t baseSteps);

  //* Stop recording and send every batch still waiting in the mailbox.
  void stopLogging();

  bool isLogging() const { return logging_; }

  //* Counters of the last recording, reported in "EVT run_end".
  uint32_t samplesRecorded() const { return samples_; }
  uint32_t fifoOverruns() const { return overruns_; }      //* sensor FIFO overflowed
  uint32_t batchesDropped() const { return dropped_; }     //* mailbox was full

  //* ---- Called from loop() -------------------------------------------------

  //* Send queued batches as binary frames while the serial port has room.
  void pumpFrames();

  //* ---- The "adxl" command -------------------------------------------------

  //* Average about 25 ms of samples (up to 33 of them) in g per axis, e.g. to
  //* check the mounting: lying flat, z should read +1 g. Tries to find the
  //* sensor again if it was missing at boot. sampleCount = samples averaged.
  ReadResult readAverage(float averageG[3], uint8_t &sampleCount);

 private:
  //* One FIFO read: up to 33 samples (32 in the FIFO + the newest in the
  //* output registers) with the time and position when it was read.
  struct Batch {
    uint32_t tUs;      //* micros() since playback start, just before the FIFO read
    int32_t posSteps;  //* motor position rel. to the start, same instant
    uint16_t seq;
    uint8_t n;
    uint8_t flags;     //* bit 0: FIFO overrun before this batch
    int16_t xyz[3 * Adxl345::FIFO_DEPTH];
  };

  //* FreeRTOS calls a plain function with a void* argument; this passes the
  //* call on to the object's runTask().
  static void taskEntry(void *self);
  void runTask();

  //* Write one Batch to the serial port as a binary frame (format at the top).
  void sendFrame(const Batch &b);

  Motor &motor_;
  Adxl345 sensor_;
  bool sensorOk_ = false;

  QueueHandle_t mailbox_ = nullptr;       //* Batches from the task to loop()
  SemaphoreHandle_t busMutex_ = nullptr;  //* one SPI user at a time

  //* "volatile": written by one thread and read by another, so the compiler
  //* must read them from memory every time instead of caching them.
  volatile bool logging_ = false;
  volatile uint32_t t0Us_ = 0;
  volatile int32_t baseSteps_ = 0;
  volatile uint32_t dropped_ = 0, overruns_ = 0, samples_ = 0;
  uint16_t nextSeq_ = 0;

  Batch taskBatch_;  //* filled by the task
  Batch sendBatch_;  //* emptied by loop()
};
