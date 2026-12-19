//* command_handler.cpp — see command_handler.h for the protocol and command list.
//*
//* NOTE: cli/shake.py parses these reply lines by their key=value names.
//* Change the wording of a reply only together with the CLI.
#include "command_handler.h"

//* ============================================================================
//* Reading lines
//* ============================================================================

void CommandHandler::pollSerial() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r') continue;  //* Windows-style line ends send "\r\n"
    if (c == '\n') {
      lineBuffer_[lineLength_] = '\0';  //* end the C string
      handleLine(lineBuffer_);
      lineLength_ = 0;
    } else if (lineLength_ < sizeof lineBuffer_ - 1) {
      lineBuffer_[lineLength_++] = c;
    }
    //* (characters beyond the buffer size are dropped)
  }
}

void CommandHandler::handleLine(char *line) {
  //* strtok() cuts the line at spaces/tabs; each call returns the next word,
  //* or nullptr when there are no more.
  char *command = strtok(line, " \t");
  if (!command) return;  //* empty line
  char *arg1 = strtok(nullptr, " \t");
  char *arg2 = strtok(nullptr, " \t");
  char *arg3 = strtok(nullptr, " \t");

  if (!strcmp(command, "ping")) Serial.println("OK pong fw=" FW_VERSION);
  else if (!strcmp(command, "status")) cmdStatus();
  else if (!strcmp(command, "config")) settings_.printAsReply();
  else if (!strcmp(command, "profile")) cmdProfile();
  else if (!strcmp(command, "set")) cmdSet(arg1, arg2);
  else if (!strcmp(command, "enable")) cmdEnable();
  else if (!strcmp(command, "disable")) cmdDisable();
  else if (!strcmp(command, "jog")) cmdJog(arg1, arg2);
  else if (!strcmp(command, "move")) cmdMove(arg1, arg2);
  else if (!strcmp(command, "start")) cmdStart(arg1);
  else if (!strcmp(command, "setref")) cmdSetRef(arg1);
  else if (!strcmp(command, "run")) cmdRun(arg1);
  else if (!strcmp(command, "sine")) cmdSine(arg1, arg2, arg3);
  else if (!strcmp(command, "adxl")) cmdAdxl();
  else if (!strcmp(command, "hx")) cmdHx(arg1);
  else if (!strcmp(command, "stop")) cmdStop();
  else if (!strcmp(command, "abort")) cmdAbort();
  else Serial.printf("ERR unknown command '%s'\n", command);
}

//* ============================================================================
//* Information
//* ============================================================================

//* status -> OK en=<motor on> ref=<referenced> run=<busy> play=<playback active>
//*           pos_mm=<position> dir_inv=<setting> adxl=<sensor found>
void CommandHandler::cmdStatus() {
  Serial.printf("OK en=%d ref=%d run=%d play=%d pos_mm=%.3f dir_inv=%d adxl=%d\n",
                motor_.isEnabled(), motor_.isReferenced(), isBusy(),
                playback_.isActive(), motor_.positionMm(),
                settings_.directionInverted, logger_.isSensorOk());
}

//* profile -> OK name=... n_ms=<length> crc=<checksum> min_mm=... max_mm=...
//* min_mm / max_mm: how far the record goes left / right of the start (mm).
void CommandHandler::cmdProfile() {
  Serial.printf("OK name=%s n_ms=%lu crc=%08lx min_mm=%.3f max_mm=%.3f\n",
                TrajectorySource::profileName(),
                (unsigned long)TrajectorySource::profileSegmentCount(),
                (unsigned long)TrajectorySource::profileCrc32(),
                Motor::stepsToMm(TrajectorySource::profileMinSteps()),
                Motor::stepsToMm(TrajectorySource::profileMaxSteps()));
}

//* ============================================================================
//* Settings
//* ============================================================================

//* set <key> <value>: change one setting, save it to flash, reply with all of
//* them (like "config").
void CommandHandler::cmdSet(const char *key, const char *valueText) {
  float value;
  if (!key || !parseFloat(valueText, value)) {
    Serial.println("ERR usage: set <key> <value>");
    return;
  }
  if (isBusy()) {
    Serial.println("ERR busy");
    return;
  }

  if (!strcmp(key, "dir_inv")) {
    bool inverted = value != 0;
    if (inverted != settings_.directionInverted) {
      settings_.directionInverted = inverted;
      motor_.setDirectionInverted(inverted);
      //* "+" now points the other way, so the position means something
      //* different: the reference has to be set again.
      motor_.forgetReference();
    }
  } else if (!strcmp(key, "ref_mm")) {
    settings_.refMm = value;
  } else if (!strcmp(key, "start_mm")) {
    settings_.startMm = value;
  } else if (!strcmp(key, "min_mm")) {
    settings_.minMm = value;
  } else if (!strcmp(key, "max_mm")) {
    settings_.maxMm = value;
  } else if (!strcmp(key, "jog_speed") && value > 0 && value <= MoveLimits::MAX_SPEED_MM_S) {
    settings_.jogSpeedMmS = value;
  } else if (!strcmp(key, "move_speed") && value > 0 && value <= MoveLimits::MAX_SPEED_MM_S) {
    settings_.moveSpeedMmS = value;
  } else if (!strcmp(key, "accel") && value > 0 && value <= MoveLimits::MAX_ACCEL_MM_S2) {
    settings_.accelMmS2 = value;
  } else if (!strcmp(key, "hx_offset")) {
    settings_.loadCellOffset = value;
  } else if (!strcmp(key, "hx_scale")) {
    settings_.loadCellScale = value;
  } else {
    //* Also reached for a known key with a value out of range (e.g. jog_speed 0).
    Serial.println("ERR unknown key or value out of range");
    return;
  }
  settings_.save();
  settings_.printAsReply();
}

//* ============================================================================
//* Motor power
//* ============================================================================

void CommandHandler::cmdEnable() {
  motor_.setEnabled(true);
  Serial.println("OK");
}

void CommandHandler::cmdDisable() {
  if (isBusy()) abortMotion("disable");
  motor_.setEnabled(false);
  Serial.println("OK");
}

//* ============================================================================
//* Ordinary moves
//* ============================================================================

//* jog <mm> [speed_mm_s]: move by <mm> from where the carriage is now
//* (negative = left). Allowed before the reference, but only short and slow.
void CommandHandler::cmdJog(const char *distanceText, const char *speedText) {
  float distanceMm, speed = settings_.jogSpeedMmS;
  if (!parseFloat(distanceText, distanceMm) ||
      (speedText && !parseFloat(speedText, speed))) {
    Serial.println("ERR usage: jog <mm> [speed_mm_s]");
    return;
  }
  if (isBusy()) {
    Serial.println("ERR busy");
    return;
  }
  if (!motor_.isReferenced() && fabsf(distanceMm) > MoveLimits::UNREFERENCED_MAX_JOG_MM) {
    Serial.printf("ERR not referenced: jog limited to +/-%.0f mm\n",
                  MoveLimits::UNREFERENCED_MAX_JOG_MM);
    return;
  }
  float targetMm = motor_.positionMm() + distanceMm;
  //* Without a reference the soft limits mean nothing (the position is only
  //* relative), so they are only checked once referenced.
  if (motor_.isReferenced() && !checkTargetInSoftLimits(targetMm)) return;
  startMoveAndReply(Motor::mmToSteps(targetMm), clampSpeed(speed));
}

//* move <rail_mm> [speed_mm_s]: go to an absolute rail position.
void CommandHandler::cmdMove(const char *targetText, const char *speedText) {
  float targetMm, speed = settings_.moveSpeedMmS;
  if (!parseFloat(targetText, targetMm) || (speedText && !parseFloat(speedText, speed))) {
    Serial.println("ERR usage: move <rail_mm> [speed_mm_s]");
    return;
  }
  moveToRailPosition(targetMm, speed);
}

//* start [speed_mm_s]: go to the start position (setting start_mm), where
//* every run and sine test begins.
void CommandHandler::cmdStart(const char *speedText) {
  float speed = settings_.moveSpeedMmS;
  if (speedText && !parseFloat(speedText, speed)) {
    Serial.println("ERR usage: start [speed_mm_s]");
    return;
  }
  moveToRailPosition(settings_.startMm, speed);
}

void CommandHandler::moveToRailPosition(float targetMm, float speedMmS) {
  if (!motor_.isReferenced()) {
    Serial.println("ERR not referenced (run setref first)");
    return;
  }
  if (isBusy()) {
    Serial.println("ERR busy");
    return;
  }
  if (!checkTargetInSoftLimits(targetMm)) return;
  startMoveAndReply(Motor::mmToSteps(targetMm), clampSpeed(speedMmS));
}

void CommandHandler::startMoveAndReply(int32_t targetSteps, float speedMmS) {
  switch (motor_.startMoveTo(targetSteps, speedMmS, settings_.accelMmS2)) {
    case Motor::MoveStart::Started:
      Serial.printf("OK target_mm=%.3f speed=%.1f\n", Motor::stepsToMm(targetSteps),
                    speedMmS);
      break;
    case Motor::MoveStart::AlreadyThere:
      //* Nothing to do, but the CLI still waits for "EVT done", so send it.
      Serial.printf("OK\nEVT done pos_mm=%.3f\n", motor_.positionMm());
      break;
    case Motor::MoveStart::RejectedByLib:
      Serial.println("ERR move rejected by stepper library");
      break;
  }
}

//* setref [rail_mm]: the carriage has been pushed by hand to the manual
//* reference (far left). Declare its position (default: setting ref_mm) and
//* power the motor so it stays there. From now on positions are rail mm.
void CommandHandler::cmdSetRef(const char *positionText) {
  float positionMm = settings_.refMm;
  if (positionText && !parseFloat(positionText, positionMm)) {
    Serial.println("ERR usage: setref [rail_mm]");
    return;
  }
  if (isBusy()) {
    Serial.println("ERR busy");
    return;
  }
  motor_.defineReferenceAt(positionMm);
  Serial.printf("OK pos_mm=%.3f\n", motor_.positionMm());
}

//* ============================================================================
//* Playbacks
//* ============================================================================

//* run [percent]: play the El Centro record from the start position, with
//* every displacement scaled by percent/100 (default 100).
void CommandHandler::cmdRun(const char *percentText) {
  float percent = 100.0f;
  if (percentText &&
      (!parseFloat(percentText, percent) || percent <= 0.0f || percent > 100.0f)) {
    Serial.println("ERR usage: run [percent 0 < p <= 100]");
    return;
  }
  if (!checkReadyToPlay()) return;

  //* Where the scaled record will take the carriage, in rail mm.
  float scale = percent / 100.0f;
  float lowestMm = settings_.startMm +
                   Motor::stepsToMm(lroundf(TrajectorySource::profileMinSteps() * scale));
  float highestMm = settings_.startMm +
                    Motor::stepsToMm(lroundf(TrajectorySource::profileMaxSteps() * scale));
  if (!checkPlayRangeInSoftLimits(lowestMm, highestMm)) return;

  playback_.source().useProfile(scale);
  if (!playback_.start()) {
    Serial.println("ERR could not queue the first segments");
    return;
  }
  Serial.printf(
      "OK run src=%s pct=%.1f n_ms=%lu crc=%08lx lo_mm=%.2f hi_mm=%.2f adxl=%d adxl_hz=%u\n",
      TrajectorySource::profileName(), percent,
      (unsigned long)TrajectorySource::profileSegmentCount(),
      (unsigned long)TrajectorySource::profileCrc32(), lowestMm, highestMm,
      logger_.isSensorOk(), (unsigned)AccelLogger::SENSOR_RATE_HZ);
}

//* sine <f_hz> <amp_mm> [cycles]: a sine of amplitude amp_mm (so +-amp_mm
//* about the start position) at f_hz, for `cycles` periods (default 10), with
//* a smooth start and end (see trajectory_source.h).
void CommandHandler::cmdSine(const char *frequencyText, const char *amplitudeText,
                             const char *cyclesText) {
  float frequencyHz, amplitudeMm, cycles = 10;
  if (!parseFloat(frequencyText, frequencyHz) || !parseFloat(amplitudeText, amplitudeMm) ||
      (cyclesText && !parseFloat(cyclesText, cycles)) || frequencyHz < 0.05f ||
      frequencyHz > 20.0f || amplitudeMm <= 0.0f || cycles < 1.0f || cycles > 2000.0f) {
    Serial.println("ERR usage: sine <f_hz 0.05..20> <amp_mm> [cycles, default 10]");
    return;
  }

  //* For y = A sin(w t): peak speed = w A, peak acceleration = w^2 A,
  //* with w = 2 pi f.
  float omega = 2.0f * PI * frequencyHz;
  float peakSpeed = omega * amplitudeMm;
  float peakAccel = omega * omega * amplitudeMm;
  if (peakSpeed > Playback::SINE_MAX_SPEED_MM_S || peakAccel > Playback::SINE_MAX_ACCEL_MM_S2) {
    Serial.printf("ERR peak %.0f mm/s, %.0f mm/s^2 exceeds %.0f mm/s, %.0f mm/s^2\n",
                  peakSpeed, peakAccel, Playback::SINE_MAX_SPEED_MM_S,
                  Playback::SINE_MAX_ACCEL_MM_S2);
    return;
  }
  if (!checkReadyToPlay()) return;
  if (!checkPlayRangeInSoftLimits(settings_.startMm - amplitudeMm,
                                  settings_.startMm + amplitudeMm))
    return;

  TrajectorySource &source = playback_.source();
  source.useSine(amplitudeMm * Mechanics::MICROSTEPS_PER_MM, frequencyHz, cycles);
  if (!playback_.start()) {
    Serial.println("ERR could not queue the first segments");
    return;
  }
  Serial.printf("OK sine f=%.3f amp_mm=%.2f cycles=%.1f n_ms=%lu adxl=%d adxl_hz=%u\n",
                frequencyHz, amplitudeMm, cycles, (unsigned long)source.segmentCount(),
                logger_.isSensorOk(), (unsigned)AccelLogger::SENSOR_RATE_HZ);
}

//* stop: slow down and stop. A ramp move still ends with "EVT done", a
//* playback with "EVT run_end reason=stop".
void CommandHandler::cmdStop() {
  if (playback_.isActive())
    playback_.requestStop();
  else
    motor_.decelerateToStop();
  Serial.println("OK");
}

void CommandHandler::cmdAbort() {
  abortMotion("command");
  Serial.println("OK");
}

//* ============================================================================
//* Sensors
//* ============================================================================

//* adxl -> OK devid=0xe5 n=<samples> ax=<g> ay=<g> az=<g>
//* Lying flat and still, the deck should read about ax=0 ay=0 az=+1.
void CommandHandler::cmdAdxl() {
  float averageG[3];
  uint8_t sampleCount = 0;
  switch (logger_.readAverage(averageG, sampleCount)) {
    case AccelLogger::ReadResult::BusyLogging:
      Serial.println("ERR busy (logging)");
      break;
    case AccelLogger::ReadResult::SensorNotFound:
      Serial.printf("ERR ADXL345 not found (devid=0x%02x, expected 0xe5)\n",
                    logger_.sensorDeviceId());
      break;
    case AccelLogger::ReadResult::Ok:
      Serial.printf("OK devid=0x%02x n=%u ax=%.4f ay=%.4f az=%.4f\n",
                    logger_.sensorDeviceId(), sampleCount, averageG[0], averageG[1],
                    averageG[2]);
      break;
  }
}

//* hx <1|0>: load-cell stream on / off (see load_cell_stream.h). Refused
//* during a playback, which needs the serial link for accelerometer data.
void CommandHandler::cmdHx(const char *onText) {
  float on;
  if (!parseFloat(onText, on)) {
    Serial.println("ERR usage: hx <1|0>");
    return;
  }
  if (on != 0 && playback_.isActive()) {
    Serial.println("ERR busy");
    return;
  }
  loadCell_.setStreaming(on != 0);
  Serial.printf("OK hx=%d\n", loadCell_.isStreaming());
}

//* ============================================================================
//* Helpers
//* ============================================================================

bool CommandHandler::isBusy() const {
  return motor_.hasUnreportedMove() || motor_.isStepperRunning() || playback_.isActive();
}

void CommandHandler::abortMotion(const char *why) {
  bool wasMoving = motor_.hasUnreportedMove() || playback_.isActive();
  if (playback_.isActive()) {
    //* During a playback, do NOT throw away the library's queue (forceStop):
    //* that would leave it ignoring the next playback's commands. Instead
    //* the playback task just stops adding segments, and the <= 12 ms still
    //* queued go to a driver that is switched off below.
    playback_.requestAbort();
    motor_.emergencyStop(false);
  } else {
    motor_.emergencyStop(true);
  }
  Serial.printf("EVT abort reason=%s was_moving=%d\n", why, wasMoving);
}

bool CommandHandler::checkTargetInSoftLimits(float targetMm) {
  if (targetMm < settings_.minMm || targetMm > settings_.maxMm) {
    Serial.printf("ERR target %.2f mm outside soft limits [%.2f, %.2f]\n", targetMm,
                  settings_.minMm, settings_.maxMm);
    return false;
  }
  return true;
}

bool CommandHandler::checkReadyToPlay() {
  if (!motor_.isReferenced()) {
    Serial.println("ERR not referenced (run setref first)");
    return false;
  }
  if (isBusy()) {
    Serial.println("ERR busy");
    return false;
  }
  if (!isAtStartPosition()) {
    Serial.printf("ERR not at the start position %.2f mm (pos %.2f): run 'start' first\n",
                  settings_.startMm, motor_.positionMm());
    return false;
  }
  return true;
}

bool CommandHandler::checkPlayRangeInSoftLimits(float lowestMm, float highestMm) {
  if (lowestMm < settings_.minMm || highestMm > settings_.maxMm) {
    Serial.printf("ERR motion spans %.2f ... %.2f mm, outside soft limits [%.2f, %.2f]\n",
                  lowestMm, highestMm, settings_.minMm, settings_.maxMm);
    return false;
  }
  return true;
}

bool CommandHandler::isAtStartPosition() const {
  return abs(motor_.positionSteps() - Motor::mmToSteps(settings_.startMm)) <= 2;
}

float CommandHandler::clampSpeed(float speedMmS) const {
  float maxSpeed = motor_.isReferenced() ? MoveLimits::MAX_SPEED_MM_S
                                         : MoveLimits::UNREFERENCED_MAX_SPEED_MM_S;
  return constrain(speedMmS, 0.5f, maxSpeed);
}

bool CommandHandler::parseFloat(const char *text, float &out) {
  if (!text) return false;
  char *end;
  out = strtof(text, &end);
  //* end == text: no number at all; *end != '\0': junk after the number.
  return end != text && *end == '\0' && isfinite(out);
}
