//* ============================================================================
//* command_handler.h — reads text commands from the laptop and runs them.
//*
//* PROTOCOL (one command per line, words separated by spaces)
//*   Every command gets exactly ONE reply line, starting with "OK" or "ERR".
//*   Other lines may arrive at any time:
//*     EVT ...   something happened by itself (a move finished, a run ended)
//*     LOAD ...  a load-cell reading (only while "hx 1" is on)
//*     binary    accelerometer frames during a run (see accel_logger.h)
//*   The laptop side is cli/shake.py; README.md has the full command table.
//*
//* COMMANDS
//*   ping                     check the link            -> OK pong fw=<version>
//*   status                   power, reference, motion, position
//*   config                   all settings (see settings.h)
//*   profile                  facts about the compiled-in earthquake record
//*   set <key> <value>        change and save one setting
//*   enable / disable         motor current on / off (off also drops the reference)
//*   jog <mm> [speed]         move relative to the current position
//*   move <rail_mm> [speed]   move to a rail position (needs the reference)
//*   start [speed]            move to the start position (start_mm)
//*   setref [rail_mm]         "the carriage is now at rail_mm" (default ref_mm)
//*   run [percent]            play the earthquake, optionally scaled down
//*   sine <f_hz> <amp_mm> [cycles]   play a sine test
//*   adxl                     one averaged accelerometer reading (in g)
//*   hx <1|0>                 load-cell stream on / off
//*   stop                     slow down and stop (a run ends with reason=stop)
//*   abort                    stop AT ONCE and switch the motor current off
//*
//* SAFETY RULES ENFORCED HERE
//*   - Nothing moves while something else is moving ("ERR busy").
//*   - Before "setref", jogs are limited to +-100 mm at <= 20 mm/s and "move",
//*     "start", "run" and "sine" are refused.
//*   - After "setref", every target must lie inside the soft limits
//*     [min_mm, max_mm]; a run or sine is checked over its WHOLE motion
//*     before it starts.
//*   - Runs and sines must begin at the start position.
//* ============================================================================
#pragma once
#include <Arduino.h>

#include "accel_logger.h"
#include "load_cell_stream.h"
#include "motor.h"
#include "playback.h"
#include "settings.h"

class CommandHandler {
 public:
  CommandHandler(Settings &settings, Motor &motor, Playback &playback,
                 AccelLogger &logger, LoadCellStream &loadCell)
      : settings_(settings), motor_(motor), playback_(playback),
        logger_(logger), loadCell_(loadCell) {}

  //* Call from loop(): collects incoming characters and runs each command
  //* as soon as its line is complete (ended by '\n'; '\r' is ignored).
  void pollSerial();

 private:
  //* Split one line into a command word and up to 3 arguments, then run it.
  void handleLine(char *line);

  //* ---- One method per command (arguments may be nullptr = not given) -----
  void cmdStatus();
  void cmdProfile();
  void cmdSet(const char *key, const char *valueText);
  void cmdEnable();
  void cmdDisable();
  void cmdJog(const char *distanceText, const char *speedText);
  void cmdMove(const char *targetText, const char *speedText);
  void cmdStart(const char *speedText);
  void cmdSetRef(const char *positionText);
  void cmdRun(const char *percentText);
  void cmdSine(const char *frequencyText, const char *amplitudeText, const char *cyclesText);
  void cmdAdxl();
  void cmdHx(const char *onText);
  void cmdStop();
  void cmdAbort();

  //* ---- Helpers --------------------------------------------------------------

  //* true while anything is moving: a jog/move, steps still being sent, or a
  //* playback.
  bool isBusy() const;

  //* Immediate stop with the motor switched off; prints "EVT abort ...".
  void abortMotion(const char *why);

  //* Shared by move and start: check the target, then start the ramp move
  //* and print the reply.
  void moveToRailPosition(float targetMm, float speedMmS);

  //* Start a ramp move and print its reply ("OK target_mm=..." or ERR).
  void startMoveAndReply(int32_t targetSteps, float speedMmS);

  //* Each of these prints the ERR line itself and returns false if the
  //* check fails.
  bool checkTargetInSoftLimits(float targetMm);
  bool checkReadyToPlay();
  bool checkPlayRangeInSoftLimits(float lowestMm, float highestMm);

  //* true if the carriage is within 2 microsteps of start_mm.
  bool isAtStartPosition() const;

  //* Limit a requested speed to what is allowed right now (slower before
  //* the reference is set).
  float clampSpeed(float speedMmS) const;

  //* Strict number parsing: the whole text must be a finite number.
  //* Returns false for nullptr, "", "12abc", "nan", ...
  static bool parseFloat(const char *text, float &out);

  Settings &settings_;
  Motor &motor_;
  Playback &playback_;
  AccelLogger &logger_;
  LoadCellStream &loadCell_;

  //* The line being received (commands are short; longer lines are cut).
  char lineBuffer_[128];
  size_t lineLength_ = 0;
};
