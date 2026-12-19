//* ============================================================================
//* settings.h — user settings that survive a power cycle.
//*
//* The ESP32 has a small key/value store in its flash memory called NVS
//* ("non-volatile storage"); the Arduino "Preferences" library reads and writes
//* it. Every value below is stored there under a short key (e.g. "start_mm")
//* and changed from the laptop with the serial command "set <key> <value>".
//* After a reflash or on a brand-new board the DEFAULT_... values are used.
//*
//* All positions are "rail coordinates": millimetres along the rail measured
//* from the motor-end rail end (x = 0, LEFT) toward the idler end (RIGHT).
//* A position always means where the CENTRE of the carriage is.
//* ============================================================================
#pragma once
#include <Arduino.h>

class Settings {
 public:
  //* ---- Defaults (used when nothing has been saved yet) ----------------------
  static constexpr bool DEFAULT_DIRECTION_INVERTED = false;
  static constexpr float DEFAULT_REF_MM = 110.0f;
  static constexpr float DEFAULT_START_MM = 393.0f;
  static constexpr float DEFAULT_MIN_MM = 105.0f;
  static constexpr float DEFAULT_MAX_MM = 560.0f;
  static constexpr float DEFAULT_JOG_SPEED_MM_S = 20.0f;
  static constexpr float DEFAULT_MOVE_SPEED_MM_S = 50.0f;
  static constexpr float DEFAULT_ACCEL_MM_S2 = 300.0f;
  static constexpr float DEFAULT_LOADCELL_OFFSET = 0.0f;
  static constexpr float DEFAULT_LOADCELL_SCALE = 0.0f;

  //* ---- The settings themselves (key in NVS / in the "set" command) ---------

  //* "dir_inv": flip the DIR signal. Which way the motor turns for a given DIR
  //* level depends on how the motor coils are wired, so this is found by a
  //* test move and then set so that a POSITIVE move goes RIGHT (to the idler).
  bool directionInverted = DEFAULT_DIRECTION_INVERTED;

  //* "ref_mm": rail position of the carriage centre when it is pushed by hand
  //* to the manual left reference (far left, about 10 mm from the end).
  //* There are no limit switches; "setref" declares "the carriage is here now".
  float refMm = DEFAULT_REF_MM;

  //* "start_mm": rail position where every earthquake run / sine test starts.
  float startMm = DEFAULT_START_MM;

  //* "min_mm" / "max_mm": soft limits. Once the carriage is referenced, no move
  //* or playback is allowed to go outside [minMm, maxMm].
  float minMm = DEFAULT_MIN_MM;
  float maxMm = DEFAULT_MAX_MM;

  //* "jog_speed": default speed of "jog" (mm/s).
  float jogSpeedMmS = DEFAULT_JOG_SPEED_MM_S;
  //* "move_speed": default speed of "move" and "start" (mm/s).
  float moveSpeedMmS = DEFAULT_MOVE_SPEED_MM_S;
  //* "accel": acceleration used by jog / move / start (mm/s^2).
  float accelMmS2 = DEFAULT_ACCEL_MM_S2;

  //* "hx_offset" / "hx_scale": load-cell calibration. The firmware only stores
  //* them; the laptop CLI reads them back and converts raw readings to grams:
  //*   grams = (raw - hx_offset) / hx_scale       (hx_scale 0 = not calibrated)
  float loadCellOffset = DEFAULT_LOADCELL_OFFSET;
  float loadCellScale = DEFAULT_LOADCELL_SCALE;

  //* ---- Methods ---------------------------------------------------------------

  //* Read every setting from NVS (missing keys get their default).
  void load();

  //* Write every setting to NVS.
  void save();

  //* Print all settings as the reply line of the "config" command:
  //*   OK dir_inv=0 ref_mm=110.00 start_mm=393.00 ...
  void printAsReply() const;

 private:
  //* All keys live in one NVS "namespace" (a named group of keys).
  static constexpr const char *NVS_NAMESPACE = "shake";
};
