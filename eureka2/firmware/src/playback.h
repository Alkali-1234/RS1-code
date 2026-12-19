//* ============================================================================
//* playback.h — plays a prescribed motion (the earthquake or a sine test)
//* with exact millisecond timing.
//*
//* THE IDEA
//* The motion is a list of target positions, one per millisecond (a
//* "segment"), supplied by TrajectorySource. For each segment we know how
//* many microsteps to move in that millisecond, e.g. 17 steps to the right.
//* We ask the stepper hardware for exactly that: "17 pulses, evenly spaced
//* over 1 ms". Doing this for every millisecond reproduces the motion.
//*
//* THE STEP QUEUE
//* FastAccelStepper keeps a small queue (32 entries) of commands of the form
//*   { ticks, steps, direction }  =  "send `steps` pulses, one every `ticks`"
//* (with steps = 0 meaning "wait `ticks`"). One tick = 1/16 MHz = 62.5 ns, so
//* 1 ms = 16 000 ticks. The ESP32's pulse hardware executes the queue on its
//* own, with no CPU involvement and exact timing. Our job is only to keep the
//* queue topped up: a background task (runTask) wakes every millisecond and
//* adds segments until about 12 ms of motion is waiting. If the queue ever
//* ran empty the motion would stall for a moment; that is counted as an
//* "underrun" and reported at the end (it should always be 0).
//*
//* STATES
//*   Idle      nothing playing; a new playback may start.
//*   Playing   the task is feeding segments into the queue.
//*   Draining  the source has ended (or a stop has finished slowing down);
//*             waiting for the last queued steps to be executed.
//*   Finished  the motor has stopped; loop() reports "EVT run_end ..." and
//*             goes back to Idle.
//*
//* HOW A PLAYBACK ENDS (the "reason" in EVT run_end)
//*   done   the source ended normally.
//*   stop   the "stop" command: slow down at 6 m/s^2 and end.
//*   limit  a target outside the soft limits (cannot happen, because the
//*          whole motion is checked before starting, but if it did the table
//*          slows down the same way as for "stop").
//*   abort  the "abort" command: stop adding segments at once and switch the
//*          motor current off. The <= 12 ms still in the queue go to a driver
//*          that is switched off, so the carriage coasts to a stop.
//*   fault  the library refused a queue entry; the motor is switched off.
//*
//* THREADS
//* The task runs on CPU core 0; loop() and the command handler run on core 1.
//* They talk only through the few "volatile" fields below (state, stop/abort
//* requests, end reason, underrun counter). Everything else is set up by
//* loop() while the state is Idle, when the task leaves it alone.
//* ============================================================================
#pragma once
#include <Arduino.h>
#include <FastAccelStepper.h>
#include <StepperISR.h>  //* library constants (QUEUE_LEN, MIN_CMD_TICKS, ...)

#include "accel_logger.h"
#include "load_cell_stream.h"
#include "motor.h"
#include "settings.h"
#include "trajectory_source.h"

class Playback {
 public:
  enum class State : uint8_t { Idle, Playing, Draining, Finished };
  enum class EndReason : uint8_t { Done, Stop, Limit, Abort, Fault };

  //* Length of one segment in stepper-library ticks (TICKS_PER_S = 16 MHz).
  static constexpr int32_t SEGMENT_TICKS = TICKS_PER_S / 1000;  //* 1 ms

  //* Deceleration used to end a playback early ("stop" or a soft-limit hit).
  static constexpr float STOP_DECEL_MM_S2 = 6000.0f;

  //* Fastest sine test allowed (peak speed and peak acceleration).
  static constexpr float SINE_MAX_SPEED_MM_S = 700.0f;
  static constexpr float SINE_MAX_ACCEL_MM_S2 = 8000.0f;

  Playback(Motor &motor, const Settings &settings, AccelLogger &logger,
           LoadCellStream &loadCell)
      : motor_(motor), settings_(settings), logger_(logger), loadCell_(loadCell) {}

  //* Start the background task that feeds the step queue (call once in setup).
  void begin();

  //* The motion to play. Choose it (useProfile / useSine) before start().
  TrajectorySource &source() { return source_; }

  //* Start playing source() from the current motor position. The caller has
  //* already checked that the table is idle, referenced, at the start
  //* position and that the motion stays inside the soft limits.
  //* Returns false if the first segments could not be queued.
  bool start();

  //* Ask the task to end the playback (see "HOW A PLAYBACK ENDS" above).
  void requestStop() { stopRequested_ = true; }
  void requestAbort() { abortRequested_ = true; }

  //* true from start() until the end has been reported.
  bool isActive() const { return state_ != State::Idle; }
  State state() const { return state_; }

  //* micros() at the moment the step queue was started.
  uint32_t startTimeUs() const { return startTimeUs_; }

  //* Call from loop(): once the playback is Finished, stop the logger and
  //* print "EVT run_end reason=... ms=... pos_mm=... underruns=... ...".
  void pollForEnd();

  //* Entry point for the FreeRTOS task; self = the Playback object. Public
  //* only so the host test can run the task loop in simulated time.
  static void taskEntry(void *self);

 private:
  void runTask();

  //* Next target position (microsteps rel. to the start). Comes from the
  //* source, or from the slow-down curve after a stop. false = the end.
  bool nextTarget(int32_t &targetSteps);

  //* Switch from the source to a slow-down curve, starting at the current
  //* speed, and remember why.
  void beginDeceleration(EndReason why);

  //* Add segments until about 12 ms of motion is queued. startQueue: let the
  //* hardware start executing (false only while pre-filling in start()).
  //* Returns false if the library refused an entry.
  bool fillQueue(bool startQueue);

  //* Queue one 1 ms segment that moves `delta` microsteps.
  bool queueSegment(int32_t delta, bool startQueue);

  //* Put one command into the library's queue, retrying briefly if it is full.
  bool addQueueEntry(uint16_t ticks, uint8_t steps, bool countUp, bool startQueue);

  Motor &motor_;
  const Settings &settings_;
  AccelLogger &logger_;
  LoadCellStream &loadCell_;
  TrajectorySource source_;

  //* ---- Shared between loop() and the task ("volatile", see above) --------
  volatile State state_ = State::Idle;
  volatile bool stopRequested_ = false;   //* set by loop(): slow down and end
  volatile bool abortRequested_ = false;  //* set by loop(): stop queueing at once
  volatile EndReason endReason_ = EndReason::Done;
  volatile uint32_t underruns_ = 0;       //* times the queue was found empty

  //* ---- Used by the task only (set up by start()) ------------------------
  int32_t startSteps_ = 0;                  //* absolute motor position at the start
  int32_t minSteps_ = 0, maxSteps_ = 0;     //* soft limits, absolute microsteps
  int32_t lastTarget_ = 0;                  //* last queued target, rel. to the start
  //* The last 4 targets, oldest at recentIndex_, to estimate the speed when
  //* a stop begins (a single 1 ms difference is too coarse: whole steps).
  int32_t recentTargets_[4] = {0, 0, 0, 0};
  uint8_t recentIndex_ = 0;
  bool lastDirectionUp_ = true;             //* direction of the last queued entry
  int32_t tickCarry_ = 0;                   //* rounding left over from the last segment
  bool decelerating_ = false;
  float decelSpeed_ = 0;                    //* microsteps per ms (signed)
  float decelPosition_ = 0;                 //* microsteps rel. to the start
  uint32_t startTimeUs_ = 0;
};
