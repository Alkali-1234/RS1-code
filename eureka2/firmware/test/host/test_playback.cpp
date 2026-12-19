//* Host test of the firmware's playback path (../../src/*.cpp).
//*
//* "Host" = it runs on the laptop, not on the ESP32. The firmware sources are
//* compiled against the fake Arduino / FreeRTOS / FastAccelStepper headers in
//* mock/. The fake step queue is executed in simulated time, so we can check
//* exactly what the motor driver would receive, pulse by pulse.
//*
//*   c++ -std=c++17 -O2 -I mock -I ../../src test_playback.cpp ../../src/*.cpp -o /tmp/test_playback && /tmp/test_playback
//*
//* Checks: executed position vs. the profile every ms, DIR setup before each
//* step, no queue underruns, return to start, and the stop / abort / sine /
//* error paths. Also the HX711 bit-bang and the LOAD stream.

#include "board_config.h"
#include "motion_profile.h"
#include "motor.h"
#include "playback.h"
#include "settings.h"

//* Defined in ../../src/main.cpp.
void setup();
void loop();
extern Motor motor;
extern Playback playback;

#include <functional>
#include <map>
#include <stdexcept>

HardwareSerial Serial;
SPIClass SPI;
StepperQueue fas_queue[1];
FastAccelStepper theStepper;
uint64_t sim::ticks = 0;
bool enPinHigh = true;

//* Fake HX711: DT low = conversion ready; SCK rising clocks out 24 bits MSB
//* first, the 25th pulse leaves DT high until the next conversion.
struct FakeHx {
  int32_t value = 0;
  bool converted = false;  //* a conversion is waiting
  int pulses = 0, pulsesDone = 0;
  bool sck = false;
  bool dt() const {
    if (!pulses) return !converted;
    return pulses <= 24 ? (value >> (24 - pulses)) & 1 : true;
  }
  void clock(bool level) {
    if (level && !sck && (converted || pulses)) pulses++;
    if (!level && sck && pulses == 25) {
      pulses = 0;
      converted = false;
      pulsesDone += 25;
    }
    sck = level;
  }
} fakeHx;

void digitalWrite(uint8_t pin, uint8_t v) {
  if (pin == Pins::MOTOR_ENABLE) enPinHigh = v;
  if (pin == Pins::LOADCELL_SCK) fakeHx.clock(v);
}
int digitalRead(uint8_t pin) { return pin == Pins::LOADCELL_DT ? fakeHx.dt() : HIGH; }
FastAccelStepper *FastAccelStepperEngine::stepperConnectToPin(uint8_t) { return &theStepper; }

//* ---- simulated step queue ------------------------------------------------------
void FastAccelStepper::forceStop() { fas_queue[0].ignore_commands = true; }

AqeResultCode FastAccelStepper::addQueueEntry(const stepper_command_s *c, bool start) {
  if (c) {
    if (dur(*c) < MIN_CMD_TICKS) minCmdViolations++;
    if (fas_queue[0].ignore_commands) return AQE_OK;  //* dropped, like the library
    if (q.size() >= QUEUE_LEN) return AqeResultCode::QueueFull;
    if (q.empty() && !running && c->count_up != dirUp) {
      dirUp = c->count_up;  //* set directly when idle
      dirs.push_back({sim::ticks, dirUp});
    }
    q.push_back({*c});
    entriesAdded++;
  }
  if (start && !running && !q.empty()) {
    running = true;
    curStart = sim::ticks;
    curDone = 0;
  }
  return AQE_OK;
}

void FastAccelStepper::advanceTo(uint64_t t) {
  while (running && !q.empty()) {
    const stepper_command_s &c = q.front().c;
    if (curDone == 0 && c.count_up != dirUp) {  //* toggle at entry start
      dirUp = c.count_up;
      dirs.push_back({curStart, dirUp});
    }
    while (curDone < c.steps && curStart + (uint64_t)curDone * c.ticks <= t) {
      steps.push_back({curStart + (uint64_t)curDone * c.ticks, dirUp});
      pos += dirUp ? 1 : -1;
      curDone++;
    }
    uint64_t end = curStart + dur(c);
    if (end > t) return;
    q.pop_front();
    curStart = end;
    curDone = 0;
    if (q.empty()) running = false;
  }
}

//* ---- simulation driver ------------------------------------------------------------
struct ExitLoop {};
std::map<uint32_t, std::string> schedule;  //* ms since run start -> command
uint64_t runStartTicks = 0;
std::function<void(uint32_t)> perMs;

void sim::delayTaskMs(uint32_t ms) {
  for (uint32_t k = 0; k < ms; k++) {
    sim::ticks += Playback::SEGMENT_TICKS;
    theStepper.advanceTo(sim::ticks);
    uint32_t msRun = (uint32_t)((sim::ticks - runStartTicks) / Playback::SEGMENT_TICKS);
    if (perMs) perMs(msRun);
    auto it = schedule.find(msRun);
    if (it != schedule.end()) Serial.in += it->second + "\n";
    loop();
    if (playback.state() == Playback::State::Idle || msRun > 200000) throw ExitLoop{};
  }
}

int failures = 0;
#define CHECK(cond, ...)                                    \
  do {                                                      \
    if (!(cond)) {                                          \
      failures++;                                           \
      printf("  FAIL %s:%d  %s  ", __FILE__, __LINE__, #cond); \
      printf(__VA_ARGS__);                                  \
      printf("\n");                                         \
    }                                                       \
  } while (0)

std::string cmd(const std::string &s) {
  Serial.out.clear();
  Serial.in += s + "\n";
  loop();
  std::string r = Serial.out;
  while (!r.empty() && r.back() == '\n') r.pop_back();
  return r;
}

//* Start a run with `c`, simulate until the firmware is idle again; returns the run_end line.
std::string play(const std::string &c) {
  theStepper.steps.clear();
  theStepper.dirs.clear();
  std::string r = cmd(c);
  printf("  > %s\n  < %s\n", c.c_str(), r.c_str());
  if (r.rfind("OK", 0) != 0) return r;
  runStartTicks = (uint64_t)playback.startTimeUs() * 16;
  Serial.out.clear();
  try {
    Playback::taskEntry(&playback);  //* returns via ExitLoop once the firmware is idle again
  } catch (ExitLoop &) {
  }
  //* the ADXL is absent on the host, so the output is text only
  size_t p = Serial.out.find("EVT run_end");
  std::string end = p == std::string::npos ? "" : Serial.out.substr(p, Serial.out.find('\n', p) - p);
  printf("  < %s\n", end.c_str());
  return end;
}

std::string kv(const std::string &line, const std::string &key) {
  size_t p = line.find(" " + key + "=");
  if (p == std::string::npos) return "";
  p += key.size() + 2;
  return line.substr(p, line.find(' ', p) - p);
}

//* Every step must come >= 650 ns after the last DIR change (DRV8825 setup).
uint64_t minDirToStepTicks() {
  uint64_t best = UINT64_MAX;
  size_t d = 0;
  for (const auto &s : theStepper.steps) {
    while (d + 1 < theStepper.dirs.size() && theStepper.dirs[d + 1].t <= s.t) d++;
    if (d < theStepper.dirs.size() && theStepper.dirs[d].t <= s.t) best = std::min(best, s.t - theStepper.dirs[d].t);
  }
  return best;
}

uint64_t minStepGapTicks() {
  uint64_t best = UINT64_MAX;
  for (size_t i = 1; i < theStepper.steps.size(); i++)
    best = std::min(best, theStepper.steps[i].t - theStepper.steps[i - 1].t);
  return best;
}

int main() {
  setup();
  printf("boot: %s", Serial.out.c_str());
  const int32_t start = Motor::mmToSteps(Settings::DEFAULT_START_MM);

  printf("\n[errors before referencing]\n");
  CHECK(cmd("run").rfind("ERR not referenced", 0) == 0, "%s", Serial.out.c_str());
  cmd("abort");  //* idle abort -> forceStop(): leaves the queue ignoring commands
  CHECK(fas_queue[0].ignore_commands, "mock should now ignore commands");
  cmd("setref 380");
  CHECK(cmd("run").rfind("ERR not at the start", 0) == 0, "%s", Serial.out.c_str());
  cmd("setref 393");
  CHECK(cmd("run 0").rfind("ERR usage", 0) == 0, "run 0 must be rejected");
  CHECK(cmd("run 150").rfind("ERR usage", 0) == 0, "run 150 must be rejected");
  CHECK(cmd("sine 5 50").rfind("ERR peak", 0) == 0, "too fast a sine must be rejected");

  printf("\n[full El Centro run, 100 %%]\n");
  std::vector<int32_t> cum(PROFILE_N + 1, 0);
  for (uint32_t i = 0; i < PROFILE_N; i++) cum[i + 1] = cum[i] + PROFILE_DELTA[i];
  int32_t maxErr = 0, lo = 0, hi = 0;
  perMs = [&](uint32_t ms) {
    int32_t rel = theStepper.pos - start;
    lo = std::min(lo, rel);
    hi = std::max(hi, rel);
    if (ms <= PROFILE_N) maxErr = std::max(maxErr, abs(rel - cum[ms]));
  };
  std::string end = play("run");
  perMs = nullptr;
  CHECK(kv(end, "reason") == "done", "%s", end.c_str());
  CHECK(kv(end, "underruns") == "0", "%s", end.c_str());
  CHECK(kv(end, "pos_mm") == "393.000", "%s", end.c_str());
  CHECK(maxErr <= 1, "executed position off the profile by %d usteps", maxErr);
  CHECK(lo == PROFILE_MIN_STEPS && hi == PROFILE_MAX_STEPS, "range %d..%d", lo, hi);
  uint64_t lastStep = theStepper.steps.back().t - runStartTicks;
  CHECK(lastStep < (uint64_t)PROFILE_N * Playback::SEGMENT_TICKS, "last step after the profile end");
  uint64_t dts = minDirToStepTicks(), gap = minStepGapTicks();
  CHECK(dts * 1e9 / TICKS_PER_S >= 650, "DIR setup only %.0f ns", dts * 1e9 / TICKS_PER_S);
  CHECK(theStepper.minCmdViolations == 0, "%u commands shorter than MIN_CMD_TICKS", theStepper.minCmdViolations);
  printf("  max |pos - profile| = %d usteps, range %.2f .. %.2f mm, %zu steps, %zu DIR changes\n",
         maxErr, lo / Mechanics::MICROSTEPS_PER_MM, hi / Mechanics::MICROSTEPS_PER_MM, theStepper.steps.size(), theStepper.dirs.size());
  printf("  min DIR->step %.1f us, min step spacing %.1f us (%.0f steps/s)\n", dts / 16.0, gap / 16.0,
         16e6 / gap);
  //* Timing: the step count at whole seconds must match the profile exactly (no drift).
  int32_t driftWorst = 0;
  {
    size_t si = 0;
    int32_t p = 0;
    for (uint32_t ms = 1000; ms <= PROFILE_N; ms += 1000) {
      uint64_t tt = runStartTicks + (uint64_t)ms * Playback::SEGMENT_TICKS;
      while (si < theStepper.steps.size() && theStepper.steps[si].t < tt)
        p += theStepper.steps[si++].up ? 1 : -1;
      driftWorst = std::max(driftWorst, abs(p - cum[ms]));
    }
  }
  CHECK(driftWorst <= 1, "position at whole seconds off by %d", driftWorst);

  printf("\n[50 %% run]\n");
  lo = hi = 0;
  perMs = [&](uint32_t) {
    lo = std::min(lo, theStepper.pos - start);
    hi = std::max(hi, theStepper.pos - start);
  };
  end = play("run 50");
  perMs = nullptr;
  CHECK(kv(end, "reason") == "done" && kv(end, "pos_mm") == "393.000", "%s", end.c_str());
  CHECK(abs(lo - PROFILE_MIN_STEPS / 2) <= 1 && abs(hi - PROFILE_MAX_STEPS / 2) <= 1, "range %d..%d", lo, hi);
  printf("  range %.2f .. %.2f mm\n", lo / Mechanics::MICROSTEPS_PER_MM, hi / Mechanics::MICROSTEPS_PER_MM);

  printf("\n[stop during the fastest part (t = 6.45 s)]\n");
  int32_t posAtStop = 0, maxDeltaAfter = 0, prev = 0;
  bool seen = false;
  perMs = [&](uint32_t ms) {
    int32_t rel = theStepper.pos - start;
    if (ms == 6452) posAtStop = rel;
    if (ms > 6460) maxDeltaAfter = std::max(maxDeltaAfter, abs(rel - prev));
    prev = rel;
    seen = true;
  };
  schedule = {{6450, "stop"}};
  end = play("run");
  schedule.clear();
  perMs = nullptr;
  float stopMm = (theStepper.pos - start - posAtStop) / Mechanics::MICROSTEPS_PER_MM;
  CHECK(kv(end, "reason") == "stop", "%s", end.c_str());
  CHECK(seen && fabsf(stopMm) < 45.0f, "stopping distance %.1f mm", stopMm);
  CHECK(cmd("status").find("ref=1") != std::string::npos, "a stop keeps the reference");
  printf("  stopped %.1f mm after the command, ended at %.2f mm\n", stopMm, motor.positionMm());
  CHECK(cmd("start").rfind("OK", 0) == 0, "back to start");

  printf("\n[sine 2 Hz, 30 mm, 5 cycles]\n");
  lo = hi = 0;
  perMs = [&](uint32_t) {
    lo = std::min(lo, theStepper.pos - start);
    hi = std::max(hi, theStepper.pos - start);
  };
  end = play("sine 2 30 5");
  perMs = nullptr;
  CHECK(kv(end, "reason") == "done" && kv(end, "pos_mm") == "393.000", "%s", end.c_str());
  CHECK(hi > 29 * 40 && hi <= 30 * 40 && lo < -29 * 40 && lo >= -30 * 40, "range %d..%d", lo, hi);
  printf("  range %.2f .. %.2f mm\n", lo / Mechanics::MICROSTEPS_PER_MM, hi / Mechanics::MICROSTEPS_PER_MM);

  printf("\n[abort at 3 s]\n");
  schedule = {{3000, "abort"}};
  end = play("run");
  schedule.clear();
  CHECK(kv(end, "reason") == "abort", "%s", end.c_str());
  CHECK(enPinHigh, "EN must be high (motor off) after abort");
  CHECK(cmd("status").find("ref=0") != std::string::npos, "abort drops the reference");

  printf("\n[HX711 stream]\n");
  sim::ticks += 100 * Playback::SEGMENT_TICKS;  //* the queue left by the abort drains
  theStepper.advanceTo(sim::ticks);
  CHECK(cmd("hx").rfind("ERR usage", 0) == 0, "hx needs an argument");
  CHECK(cmd("hx 1") == "OK hx=1", "%s", Serial.out.c_str());
  CHECK(cmd("") == "", "no conversion ready: no LOAD line, got %s", Serial.out.c_str());
  for (int32_t v : {0, 1, -1, 123456, -123456, 8388607, -8388608}) {
    fakeHx.value = v;
    fakeHx.converted = true;
    std::string r = cmd("");
    printf("  %s\n", r.c_str());
    CHECK(r.rfind("LOAD ", 0) == 0 && kv(r, "raw") == std::to_string(v), "raw %d: %s", v, r.c_str());
    CHECK(!fakeHx.converted && !fakeHx.sck, "read must end with SCK low and DT released");
  }
  CHECK(fakeHx.pulsesDone == 7 * 25, "%d SCK pulses", fakeHx.pulsesDone);
  CHECK(cmd("hx 0") == "OK hx=0", "%s", Serial.out.c_str());
  fakeHx.converted = true;
  CHECK(cmd("") == "", "stream off: no LOAD line, got %s", Serial.out.c_str());
  CHECK(fakeHx.converted, "stream off: conversion left unread");
  cmd("set hx_offset -1234.5");
  CHECK(cmd("set hx_scale 412.25").find("hx_offset=-1234.5 hx_scale=412.250") != std::string::npos,
        "%s", Serial.out.c_str());

  printf("\n[a run ends the stream]\n");
  cmd("setref 393");
  cmd("hx 1");
  schedule = {{500, "hx 1"}, {1000, "abort"}};
  end = play("run");
  schedule.clear();
  CHECK(kv(end, "reason") == "abort", "%s", end.c_str());
  CHECK(Serial.out.find("ERR busy") != std::string::npos, "hx 1 refused during a run: %s", Serial.out.c_str());
  CHECK(Serial.out.find("LOAD") == std::string::npos, "no LOAD lines during a run");

  printf("\n%s (%d failure%s)\n", failures ? "FAILED" : "ALL OK", failures, failures == 1 ? "" : "s");
  return failures ? 1 : 0;
}
