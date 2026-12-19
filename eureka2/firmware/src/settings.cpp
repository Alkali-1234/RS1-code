//* settings.cpp — see settings.h for what each setting means.
#include "settings.h"

#include <Preferences.h>

//* Second argument of Preferences::begin().
constexpr bool READ_ONLY = true;
constexpr bool READ_WRITE = false;

void Settings::load() {
  Preferences prefs;
  prefs.begin(NVS_NAMESPACE, READ_ONLY);
  directionInverted = prefs.getBool("dir_inv", DEFAULT_DIRECTION_INVERTED);
  refMm = prefs.getFloat("ref_mm", DEFAULT_REF_MM);
  startMm = prefs.getFloat("start_mm", DEFAULT_START_MM);
  minMm = prefs.getFloat("min_mm", DEFAULT_MIN_MM);
  maxMm = prefs.getFloat("max_mm", DEFAULT_MAX_MM);
  jogSpeedMmS = prefs.getFloat("jog_speed", DEFAULT_JOG_SPEED_MM_S);
  moveSpeedMmS = prefs.getFloat("move_speed", DEFAULT_MOVE_SPEED_MM_S);
  accelMmS2 = prefs.getFloat("accel", DEFAULT_ACCEL_MM_S2);
  loadCellOffset = prefs.getFloat("hx_offset", DEFAULT_LOADCELL_OFFSET);
  loadCellScale = prefs.getFloat("hx_scale", DEFAULT_LOADCELL_SCALE);
  prefs.end();
}

void Settings::save() {
  Preferences prefs;
  prefs.begin(NVS_NAMESPACE, READ_WRITE);
  prefs.putBool("dir_inv", directionInverted);
  prefs.putFloat("ref_mm", refMm);
  prefs.putFloat("start_mm", startMm);
  prefs.putFloat("min_mm", minMm);
  prefs.putFloat("max_mm", maxMm);
  prefs.putFloat("jog_speed", jogSpeedMmS);
  prefs.putFloat("move_speed", moveSpeedMmS);
  prefs.putFloat("accel", accelMmS2);
  prefs.putFloat("hx_offset", loadCellOffset);
  prefs.putFloat("hx_scale", loadCellScale);
  prefs.end();
}

void Settings::printAsReply() const {
  //* The laptop CLI parses this line by its key=value names: keep them stable.
  Serial.printf(
      "OK dir_inv=%d ref_mm=%.2f start_mm=%.2f min_mm=%.2f max_mm=%.2f "
      "jog_speed=%.2f move_speed=%.2f accel=%.2f hx_offset=%.1f hx_scale=%.3f\n",
      directionInverted, refMm, startMm, minMm, maxMm, jogSpeedMmS, moveSpeedMmS,
      accelMmS2, loadCellOffset, loadCellScale);
}
