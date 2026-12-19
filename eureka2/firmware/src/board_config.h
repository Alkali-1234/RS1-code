//* ============================================================================
//* board_config.h — fixed facts about this particular shake table.
//*
//* Everything in here is decided by the hardware (which ESP32 pin is wired to
//* what, the belt and pulley, the microstepping DIP switches) and does not
//* change at run time. Values that the user CAN change at run time (soft
//* limits, speeds, the start position, ...) live in settings.h instead and are
//* stored in the ESP32's flash.
//*
//* If you rewire the board or change the pulley / microstepping, this is the
//* only file you should need to edit (and then reflash).
//* ============================================================================
#pragma once
#include <stdint.h>

//* Firmware version, reported by "ping" and in the "EVT ready" boot line, so the
//* laptop can tell which build is on the board.
#define FW_VERSION "0.3.1"

//* Serial link to the laptop. 460800 baud is the fastest rate the board's
//* CH340 USB-serial chip handles reliably on macOS (921600 arrives garbled).
constexpr uint32_t SERIAL_BAUD = 460800;

//* ----------------------------------------------------------------------------
//* ESP32 pin numbers ("GPIOxx"). See the pin map table in CLAUDE.md.
//* ----------------------------------------------------------------------------
namespace Pins {

//* Stepper driver (DRV8825 on the Keyes carrier board, 3-pin signal header).
//*   STEP: every rising edge moves the motor by one microstep.
//*   DIR:  the level selects the direction of the next steps.
//*   EN:   "enable", ACTIVE LOW: LOW = motor powered and holding its position,
//*         HIGH = motor current off, the carriage can be pushed by hand.
constexpr uint8_t MOTOR_STEP = 25;    //* board pin "S"
constexpr uint8_t MOTOR_DIR = 26;     //* board pin "D"
constexpr uint8_t MOTOR_ENABLE = 27;  //* board pin "E"

//* ADXL345 accelerometer (GY-291 module) on the ESP32's SPI bus.
//* SPI = 4 wires: clock (SCK), data from the sensor (MISO), data to the sensor
//* (MOSI) and chip select (CS, pulled LOW while we talk to the chip).
constexpr uint8_t ACCEL_SCK = 18;   //* module pin "SCL"
constexpr uint8_t ACCEL_MISO = 19;  //* module pin "SDO"
constexpr uint8_t ACCEL_MOSI = 23;  //* module pin "SDA"
constexpr uint8_t ACCEL_CS = 5;     //* module pin "CS"

//* HX711 load-cell amplifier/ADC. It has its own two-wire protocol:
//* DT = data out of the chip, SCK = clock we generate to shift the bits out.
constexpr uint8_t LOADCELL_DT = 32;
constexpr uint8_t LOADCELL_SCK = 33;

}  //* namespace Pins

//* ----------------------------------------------------------------------------
//* Mechanics: converting millimetres on the rail into motor microsteps.
//* ----------------------------------------------------------------------------
namespace Mechanics {

//* The motor turns a GT2 belt pulley with 20 teeth. GT2 teeth are 2 mm apart,
//* so one motor revolution moves the belt (and the carriage) 20 x 2 = 40 mm.
//* The motor has 200 full steps per revolution, and the driver splits each
//* full step into 8 "microsteps" (DIP switches ON-ON-OFF = 1/8 step).
//*   200 x 8 = 1600 microsteps per revolution
//*   1600 microsteps / 40 mm = 40 microsteps per mm (0.025 mm per microstep)
//* Throughout this firmware "steps" means these microsteps.
constexpr float MICROSTEPS_PER_MM = 40.0f;

}  //* namespace Mechanics

//* ----------------------------------------------------------------------------
//* Speed caps for ordinary moves ("jog", "move", "start").
//*
//* These moves use the stepper library's own speed ramp (it accelerates,
//* cruises, then decelerates). The earthquake playback does NOT use these
//* caps; it has its own limits in playback.h.
//* ----------------------------------------------------------------------------
namespace MoveLimits {

constexpr float MAX_SPEED_MM_S = 150.0f;    //* fastest allowed jog/move speed
constexpr float MAX_ACCEL_MM_S2 = 2000.0f;  //* largest allowed "accel" setting

//* Before the carriage has been referenced ("setref") the firmware does not
//* know where on the rail it is, so it could be right next to a rail end.
//* Until then only short, slow jogs are allowed.
constexpr float UNREFERENCED_MAX_JOG_MM = 100.0f;
constexpr float UNREFERENCED_MAX_SPEED_MM_S = 20.0f;

}  //* namespace MoveLimits
