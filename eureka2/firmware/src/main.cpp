//* ============================================================================
//* Shake table firmware — ESP32 DevKit V1 + DRV8825 (Keyes carrier) + NEMA17.
//*
//* WHAT THE TABLE DOES
//* A plywood deck rides on a carriage along a 700 mm rail, pulled by a toothed
//* belt and a stepper motor. The firmware replays the El Centro 1940
//* earthquake (scaled to 0.6 g) under a friction-pendulum isolator, records
//* the deck's acceleration, and sends everything to a laptop over USB.
//*
//* COORDINATES
//* x along the rail in mm. x = 0 is the motor-end rail end (LEFT); + points
//* toward the idler (RIGHT). A position is where the carriage CENTRE is.
//* There are no limit switches: the carriage is pushed by hand to a known
//* spot and "setref" declares its position. Until then, positions are only
//* relative, and only short slow jogs are allowed. After that, soft limits
//* (min_mm / max_mm) keep every move on the rail.
//*
//* FILES (each .h starts with a longer explanation)
//*   board_config.h        pins, belt/pulley maths, speed caps
//*   settings.h/.cpp       user settings stored in flash (the "set" command)
//*   motor.h/.cpp          stepper power, position, reference, ordinary moves
//*   trajectory_source.h/.cpp  the earthquake record and the sine test
//*   playback.h/.cpp       plays a trajectory with exact 1 ms timing
//*   accel_logger.h/.cpp   ADXL345 recording + binary frames to the laptop
//*   load_cell_stream.h/.cpp   HX711 readings as text lines ("hx 1")
//*   command_handler.h/.cpp    the serial command protocol
//*   adxl345.h, hx711.h    low-level sensor drivers
//*   motion_profile.h      the earthquake record (generated, do not edit)
//*
//* WHAT RUNS WHERE
//* The ESP32 has two CPU cores and runs FreeRTOS (a small operating system
//* that switches between "tasks", i.e. threads).
//*   Core 1: setup() once, then loop() over and over (Arduino's own task).
//*           loop() handles commands and sends data; nothing in it may block.
//*   Core 0: the playback task (keeps the step queue full) and the
//*           accelerometer task (empties the sensor every 4 ms).
//* The step pulses themselves come from dedicated ESP32 hardware, so their
//* timing does not depend on any of the above.
//* ============================================================================

#include <Arduino.h>

#include "accel_logger.h"
#include "board_config.h"
#include "command_handler.h"
#include "load_cell_stream.h"
#include "motor.h"
#include "playback.h"
#include "settings.h"

//* ---- The parts of the firmware (one object each) -------------------------
//* Each object gets references to the others it needs when it is created.
Settings settings;
Motor motor;
AccelLogger accelLogger(motor);
LoadCellStream loadCell(motor);
Playback playback(motor, settings, accelLogger, loadCell);
CommandHandler commands(settings, motor, playback, accelLogger, loadCell);

//* ---- Runs once at power-up / reset ---------------------------------------
void setup() {
  //* Before anything else: keep the motor unpowered while booting.
  motor.holdDriverOffDuringBoot();

  //* Large transmit buffer so accelerometer frames can queue up while the
  //* USB link is busy.
  Serial.setTxBufferSize(8192);
  Serial.begin(SERIAL_BAUD);

  settings.load();

  if (!motor.begin(settings.directionInverted)) {
    //* Without the stepper there is nothing useful to do: keep complaining.
    while (true) {
      Serial.println("ERR stepper init failed");
      delay(1000);
    }
  }

  accelLogger.begin();  //* a missing sensor is reported in "EVT ready ... adxl=0"
  loadCell.begin();
  playback.begin();

  Serial.printf("EVT ready fw=" FW_VERSION " adxl=%d\n", accelLogger.isSensorOk());
}

//* ---- Runs over and over, forever -----------------------------------------
//* Every call below returns quickly when it has nothing to do.
void loop() {
  commands.pollSerial();          //* run any complete command line
  motor.pollForFinishedMove();    //* "EVT done" when a jog/move ends
  accelLogger.pumpFrames();       //* send recorded accelerometer data
  playback.pollForEnd();          //* "EVT run_end" when a playback ends
  loadCell.poll();                //* "LOAD ..." line if a reading is ready
}
