//* ============================================================================
//* motor.h — the stepper motor that moves the carriage, and where it is.
//*
//* The motor is driven by a DRV8825 driver chip. The ESP32 tells the driver
//* what to do with three wires (see Pins in board_config.h): STEP pulses,
//* a DIR level and an EN (enable) level. The pulses themselves are produced
//* by the FastAccelStepper library, which uses the ESP32's MCPWM/PCNT hardware
//* so the timing does not depend on what the CPU is busy with.
//*
//* FastAccelStepper can be used in two ways, and this firmware uses both:
//*   1. Ramp moves ("moveTo"): the library plans acceleration, cruise and
//*      deceleration itself. Used for jog / move / start. Handled here.
//*   2. Raw queue: we push "do N steps, one every T ticks" commands into the
//*      library's queue ourselves. Used for the earthquake playback, where the
//*      exact motion is prescribed. Handled by Playback (playback.h), which
//*      gets the library object from stepper().
//*
//* Position: the library counts every step it sends, so it always knows the
//* position in microsteps relative to wherever it was when the count was last
//* set. "setref" sets that count so that it means rail millimetres (x 40).
//* Until then the position is only relative ("not referenced"). If the motor
//* current is switched off, the carriage can be pushed by hand without the
//* count changing, so switching off also drops the reference.
//* ============================================================================
#pragma once
#include <Arduino.h>
#include <FastAccelStepper.h>

#include "board_config.h"

class Motor {
 public:
  //* Result of startMoveTo().
  enum class MoveStart : uint8_t {
    Started,         //* the carriage is now moving; "EVT done" will follow
    AlreadyThere,    //* target == current position, nothing to do
    RejectedByLib,   //* FastAccelStepper refused the move
  };

  //* ---- Start-up ----------------------------------------------------------

  //* Call FIRST in setup(): drives EN high so the motor stays unpowered while
  //* the rest of the board boots (the pin floats until we configure it).
  void holdDriverOffDuringBoot();

  //* Start the stepper library and attach it to the STEP/DIR pins.
  //* Returns false if the library could not set up the STEP pin.
  bool begin(bool directionInverted);

  //* ---- Direction ---------------------------------------------------------

  //* Choose which DIR level means "positive". See Settings::directionInverted.
  void setDirectionInverted(bool inverted);

  //* ---- Power (the EN pin) ------------------------------------------------

  //* true: motor current on (it holds its position and can move).
  //* false: current off; the carriage is free and the reference is lost.
  void setEnabled(bool on);
  bool isEnabled() const { return enabled_; }

  //* ---- Position and reference --------------------------------------------

  //* "setref": the carriage is (by hand) at rail position railMm. Powers the
  //* motor so it holds there, and from now on positions are rail positions.
  void defineReferenceAt(float railMm);

  //* Forget the reference (positions are only relative again).
  void forgetReference() { referenced_ = false; }
  bool isReferenced() const { return referenced_; }

  //* Current position, as counted from the steps sent to the driver.
  int32_t positionSteps() const;
  float positionMm() const;

  //* Unit conversion. 1 mm = Mechanics::MICROSTEPS_PER_MM microsteps (40).
  static int32_t mmToSteps(float mm);
  static float stepsToMm(int32_t steps);

  //* ---- Ramp moves (jog / move / start) -----------------------------------

  //* Begin a move to an absolute position (microsteps). Does not wait: the
  //* move runs in hardware, and pollForFinishedMove() reports its end.
  MoveStart startMoveTo(int32_t targetSteps, float speedMmS, float accelMmS2);

  //* true from a successful startMoveTo() until its end has been reported.
  bool hasUnreportedMove() const { return moveInProgress_; }

  //* true while the library is still sending steps (ramp move OR raw queue).
  bool isStepperRunning() const;

  //* Slow down to a stop at the configured acceleration (the "stop" command).
  //* The pending move still ends with "EVT done".
  void decelerateToStop();

  //* Emergency stop: optionally throw away the library's queued steps, then
  //* switch the motor current off. The pending move is NOT reported as done.
  //* Pass stopStepQueue = false while a playback is running (see
  //* CommandHandler::abortMotion for why).
  void emergencyStop(bool stopStepQueue);

  //* Call from loop(): prints "EVT done pos_mm=..." once a ramp move ends.
  void pollForFinishedMove();

  //* ---- For Playback --------------------------------------------------------

  //* Direct access to the library object, for the raw step queue.
  FastAccelStepper &stepper() { return *stepper_; }

  //* After emergencyStop(true) the library sets a flag that makes its queue
  //* silently ignore every new raw command until a ramp move runs again.
  //* Playback calls this before a run so its commands are not dropped.
  void clearStaleForceStop();

 private:
  FastAccelStepperEngine engine_;
  FastAccelStepper *stepper_ = nullptr;
  bool enabled_ = false;
  bool referenced_ = false;
  bool moveInProgress_ = false;
};
