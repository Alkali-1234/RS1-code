//* motor.cpp — see motor.h for the overview.
#include "motor.h"

//* StepperISR.h is an internal header of FastAccelStepper. We only need it for
//* fas_queue[], the library's per-motor queue state (see clearStaleForceStop).
#include <StepperISR.h>

void Motor::holdDriverOffDuringBoot() {
  pinMode(Pins::MOTOR_ENABLE, OUTPUT);
  digitalWrite(Pins::MOTOR_ENABLE, HIGH);  //* EN is active low: HIGH = off
}

bool Motor::begin(bool directionInverted) {
  engine_.init();
  stepper_ = engine_.stepperConnectToPin(Pins::MOTOR_STEP);
  if (!stepper_) return false;
  setDirectionInverted(directionInverted);
  stepper_->setCurrentPosition(0);
  return true;
}

void Motor::setDirectionInverted(bool inverted) {
  //* Second argument: which DIR level counts as "positive" (true = HIGH).
  //* Third argument: delay between changing DIR and the next STEP pulse, in
  //* microseconds. The DRV8825 needs at least 650 ns. Asking for 1 us gets the
  //* library's own minimum (tens of microseconds), which is plenty.
  stepper_->setDirectionPin(Pins::MOTOR_DIR, !inverted, 1);
}

void Motor::setEnabled(bool on) {
  digitalWrite(Pins::MOTOR_ENABLE, on ? LOW : HIGH);  //* active low
  //* The driver needs a moment to wake up before it accepts the first step.
  if (on && !enabled_) delay(2);
  enabled_ = on;
  //* With the current off the carriage can be pushed by hand without the step
  //* count noticing, so the position can no longer be trusted.
  if (!on) referenced_ = false;
}

void Motor::defineReferenceAt(float railMm) {
  setEnabled(true);  //* lock the carriage where it is
  stepper_->setCurrentPosition(mmToSteps(railMm));
  referenced_ = true;
}

int32_t Motor::positionSteps() const { return stepper_->getCurrentPosition(); }

float Motor::positionMm() const { return stepsToMm(positionSteps()); }

int32_t Motor::mmToSteps(float mm) {
  return lroundf(mm * Mechanics::MICROSTEPS_PER_MM);
}

float Motor::stepsToMm(int32_t steps) {
  return steps / Mechanics::MICROSTEPS_PER_MM;
}

Motor::MoveStart Motor::startMoveTo(int32_t targetSteps, float speedMmS,
                                    float accelMmS2) {
  if (targetSteps == positionSteps()) return MoveStart::AlreadyThere;
  setEnabled(true);
  //* The library works in steps per second (Hz) and steps per second squared.
  stepper_->setSpeedInHz((uint32_t)(speedMmS * Mechanics::MICROSTEPS_PER_MM));
  stepper_->setAcceleration((int32_t)(accelMmS2 * Mechanics::MICROSTEPS_PER_MM));
  if (stepper_->moveTo(targetSteps) != MOVE_OK) return MoveStart::RejectedByLib;
  moveInProgress_ = true;
  return MoveStart::Started;
}

bool Motor::isStepperRunning() const { return stepper_->isRunning(); }

void Motor::decelerateToStop() { stepper_->stopMove(); }

void Motor::emergencyStop(bool stopStepQueue) {
  if (stopStepQueue) stepper_->forceStop();
  setEnabled(false);
  moveInProgress_ = false;
}

void Motor::pollForFinishedMove() {
  if (moveInProgress_ && !stepper_->isRunning()) {
    moveInProgress_ = false;
    Serial.printf("EVT done pos_mm=%.3f\n", positionMm());
  }
}

void Motor::clearStaleForceStop() {
  //* forceStop() sets ignore_commands so the steps still in flight are thrown
  //* away; the library only clears it when the ramp generator runs again. Our
  //* raw-queue playback never runs the ramp generator, so we clear it here.
  //* There is only one motor, so its queue is number 0.
  fas_queue[0].ignore_commands = false;
}
