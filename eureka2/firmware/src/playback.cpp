//* playback.cpp — see playback.h for the overview.
#include "playback.h"

//* The DRV8825 needs the DIR level to be stable for at least 650 ns before a
//* STEP pulse. The library cannot queue a command shorter than MIN_CMD_TICKS
//* (200 us), so a change of direction is done as a 200 us pause that carries
//* the new direction, at the start of that segment. The rest of the segment
//* (800 us) holds its steps.
constexpr uint16_t DIRECTION_PAUSE_TICKS = MIN_CMD_TICKS;

//* Keep about 12 ms of motion queued (enough to ride out the task being late
//* by a few ms), but never fill the queue completely (QUEUE_LEN = 32 entries).
constexpr uint32_t QUEUE_AHEAD_TICKS = 12 * Playback::SEGMENT_TICKS;
constexpr uint8_t QUEUE_MAX_ENTRIES = QUEUE_LEN - 8;

//* Safety check on every segment: 40 microsteps per ms = 1 m/s. A valid
//* source never comes close (the earthquake peaks at about 21).
constexpr uint32_t MAX_STEPS_PER_SEGMENT = 40;

//* Deceleration in "microsteps per ms, per ms" (the units of decelSpeed_):
//* mm/s^2 x steps/mm x (1 s / 1000 ms)^2.
constexpr float DECEL_STEPS_PER_MS2 =
    Playback::STOP_DECEL_MM_S2 * Mechanics::MICROSTEPS_PER_MM * 1e-6f;

//* FreeRTOS task settings: core 0 (loop() is on core 1), priority 5, above
//* the accelerometer task (3), because late steps are worse than late data.
constexpr uint32_t TASK_STACK_BYTES = 4096;
constexpr int TASK_PRIORITY = 5;
constexpr int TASK_CORE = 0;

//* Names printed in "EVT run_end reason=...", in EndReason order.
static const char *const END_REASON_NAMES[] = {"done", "stop", "limit", "abort", "fault"};

//* ============================================================================
//* Start-up
//* ============================================================================

void Playback::begin() {
  xTaskCreatePinnedToCore(taskEntry, "playback", TASK_STACK_BYTES, this,
                          TASK_PRIORITY, nullptr, TASK_CORE);
}

//* ============================================================================
//* Starting and ending a playback (called from loop())
//* ============================================================================

bool Playback::start() {
  //* Reset everything from the previous playback.
  stopRequested_ = false;
  abortRequested_ = false;
  endReason_ = EndReason::Done;
  underruns_ = 0;
  source_.rewind();
  lastTarget_ = 0;
  memset(recentTargets_, 0, sizeof recentTargets_);
  recentIndex_ = 0;
  startSteps_ = motor_.positionSteps();
  minSteps_ = Motor::mmToSteps(settings_.minMm);
  maxSteps_ = Motor::mmToSteps(settings_.maxMm);
  lastDirectionUp_ = true;
  tickCarry_ = 0;
  decelerating_ = false;

  //* The load-cell lines would compete with the accelerometer frames for the
  //* serial link, so the stream is switched off for the run.
  loadCell_.setStreaming(false);

  motor_.setEnabled(true);
  motor_.clearStaleForceStop();

  //* Pre-fill the queue WITHOUT starting it, so the first ~12 ms are ready
  //* before the clock starts. The state is still Idle here, so the task does
  //* not touch the queue at the same time.
  bool ok = fillQueue(false) && motor_.stepper().queueEntries() > 0;
  if (!ok) {
    state_ = State::Idle;
    return false;
  }

  //* Start the motor and the accelerometer log at the same instant. The bus
  //* lock keeps the logger task from reading the sensor in between.
  logger_.lockBus();
  logger_.clearSensorFifo();
  uint32_t t0 = micros();
  motor_.stepper().addQueueEntry(NULL, true);  //* no new entry, just "go"
  startTimeUs_ = t0;
  logger_.startLogging(t0, startSteps_);
  logger_.unlockBus();

  //* A very short source may already have ended during the pre-fill, which
  //* left the state at Draining; otherwise the task takes over now.
  if (state_ == State::Idle) state_ = State::Playing;
  return true;
}

void Playback::pollForEnd() {
  if (state_ != State::Finished) return;
  logger_.stopLogging();
  if (endReason_ == EndReason::Fault) motor_.setEnabled(false);
  Serial.printf(
      "EVT run_end reason=%s ms=%lu pos_mm=%.3f underruns=%lu samples=%lu "
      "overruns=%lu dropped=%lu\n",
      END_REASON_NAMES[(int)endReason_], (unsigned long)source_.segmentsRead(),
      motor_.positionMm(), (unsigned long)underruns_,
      (unsigned long)logger_.samplesRecorded(), (unsigned long)logger_.fifoOverruns(),
      (unsigned long)logger_.batchesDropped());
  state_ = State::Idle;
}

//* ============================================================================
//* The background task
//* ============================================================================

void Playback::taskEntry(void *self) { static_cast<Playback *>(self)->runTask(); }

void Playback::runTask() {
  for (;;) {
    State s = state_;  //* read once: loop() may change it meanwhile
    if (s == State::Playing || s == State::Draining) {
      if (abortRequested_) {
        //* Just stop adding segments; CommandHandler has already switched
        //* the motor off.
        endReason_ = EndReason::Abort;
        state_ = State::Finished;
      } else if (s == State::Playing) {
        //* If the hardware has nothing left to execute, we were too late.
        if (!motor_.stepper().isQueueRunning()) underruns_++;
        if (!fillQueue(true)) {
          endReason_ = EndReason::Fault;
          state_ = State::Finished;
        }
      } else if (!motor_.stepper().isRunning()) {
        //* Draining, and the last queued step has been executed.
        state_ = State::Finished;
      }
    }
    vTaskDelay(1);  //* sleep 1 FreeRTOS tick = 1 ms
  }
}

//* ============================================================================
//* Where to go next
//* ============================================================================

void Playback::beginDeceleration(EndReason why) {
  //* Current speed = distance over the last 4 ms / 4. recentTargets_ is a
  //* ring buffer and recentIndex_ points at its OLDEST entry (4 ms ago).
  decelSpeed_ = (lastTarget_ - recentTargets_[recentIndex_]) / 4.0f;
  decelPosition_ = lastTarget_;
  decelerating_ = true;
  endReason_ = why;
}

bool Playback::nextTarget(int32_t &targetSteps) {
  if (!decelerating_ && stopRequested_) beginDeceleration(EndReason::Stop);

  if (decelerating_) {
    //* Reduce the speed by a fixed amount every ms until it reaches 0. This
    //* is a constant deceleration of STOP_DECEL_MM_S2.
    if (fabsf(decelSpeed_) <= DECEL_STEPS_PER_MS2) return false;  //* stopped
    decelSpeed_ -= copysignf(DECEL_STEPS_PER_MS2, decelSpeed_);
    decelPosition_ += decelSpeed_;
    targetSteps = lroundf(decelPosition_);
    return true;
  }

  return source_.next(targetSteps);
}

//* ============================================================================
//* Filling the step queue
//* ============================================================================

bool Playback::fillQueue(bool startQueue) {
  FastAccelStepper &stepper = motor_.stepper();
  while (stepper.queueEntries() < QUEUE_MAX_ENTRIES &&
         stepper.ticksInQueue() < QUEUE_AHEAD_TICKS) {
    int32_t target;
    if (!nextTarget(target)) {
      //* Nothing more to add: let the queue run empty, then finish.
      state_ = State::Draining;
      return true;
    }

    //* Last line of defence: never go outside the soft limits. The whole
    //* motion was checked before the start, so this should never trigger.
    int32_t absolute = startSteps_ + target;
    if (!decelerating_ && (absolute < minSteps_ || absolute > maxSteps_)) {
      beginDeceleration(EndReason::Limit);
      continue;  //* this target is discarded; the slow-down curve takes over
    }

    if (!queueSegment(target - lastTarget_, startQueue)) return false;

    //* Remember this target for the speed estimate in beginDeceleration().
    recentTargets_[recentIndex_] = lastTarget_;
    recentIndex_ = (recentIndex_ + 1) & 3;  //* & 3 = wrap around after 4
    lastTarget_ = target;
  }
  return true;
}

bool Playback::queueSegment(int32_t delta, bool startQueue) {
  uint32_t steps = abs(delta);
  if (steps > MAX_STEPS_PER_SEGMENT) return false;

  //* Ticks available for this segment: 1 ms plus whatever rounding the
  //* previous segment left over (positive or negative, a few ticks).
  int32_t budget = SEGMENT_TICKS + tickCarry_;

  if (steps == 0) {
    //* Stand still for the whole segment (direction unchanged).
    tickCarry_ = 0;
    return addQueueEntry((uint16_t)budget, 0, lastDirectionUp_, startQueue);
  }

  bool up = delta > 0;
  if (up != lastDirectionUp_) {
    //* Direction change: a short pause carrying the new direction, so DIR is
    //* switched well before the first step (see DIRECTION_PAUSE_TICKS).
    if (!addQueueEntry(DIRECTION_PAUSE_TICKS, 0, up, startQueue)) return false;
    budget -= DIRECTION_PAUSE_TICKS;
    lastDirectionUp_ = up;
  }

  //* Spread the steps evenly: one every `ticks`, rounded to the nearest tick.
  //* steps x ticks may then be a few ticks more or less than the budget; that
  //* difference is carried into the next segment, so over the whole run the
  //* timing does not drift.
  uint16_t ticks = (budget + steps / 2) / steps;
  tickCarry_ = budget - (int32_t)ticks * (int32_t)steps;
  return addQueueEntry(ticks, (uint8_t)steps, up, startQueue);
}

bool Playback::addQueueEntry(uint16_t ticks, uint8_t steps, bool countUp,
                             bool startQueue) {
  struct stepper_command_s cmd = {.ticks = ticks, .steps = steps, .count_up = countUp};
  //* "Queue full" is temporary (the hardware is emptying it), so wait 0.1 ms
  //* and try again, up to 50 times (5 ms). Any other error is final.
  for (int attempt = 0; attempt < 50; attempt++) {
    AqeResultCode result = motor_.stepper().addQueueEntry(&cmd, startQueue);
    if (result == AQE_OK) return true;
    if (!aqeRetry(result)) return false;
    delayMicroseconds(100);
  }
  return false;
}
