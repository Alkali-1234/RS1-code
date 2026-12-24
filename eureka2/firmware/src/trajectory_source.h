//* ============================================================================
//* trajectory_source.h — WHERE the table should be, millisecond by millisecond.
//*
//* A playback is a sequence of 1 ms "segments". For each segment the source
//* gives the target position at the END of that millisecond, in microsteps
//* relative to the start position (0 = start, + = right, toward the idler).
//* Playback (playback.h) then turns the difference between two consecutive
//* targets into step pulses spread evenly over that millisecond.
//*
//* Two kinds of source exist:
//*
//*   Profile — the El Centro 1940 earthquake record. It is prepared on the
//*             laptop by tools/prep_motion.py and compiled into the firmware as
//*             motion_profile.h: one signed 8-bit number per millisecond = how
//*             many microsteps to move in that millisecond. Adding them up
//*             gives the position. It can be played at a reduced amplitude
//*             ("run 50" = every position multiplied by 0.5).
//*
//*   Sine    — a test motion  y(t) = A * envelope(t) * sin(2 pi f t),
//*             computed on the fly. The envelope rises smoothly from 0 to 1
//*             and falls back to 0 at the end, so the table never jumps. There
//*             is 1 s of standing still before and after, so a measurement of
//*             the deck shows the at-rest level.
//* ============================================================================
#pragma once
#include <Arduino.h>

class TrajectorySource {
 public:
  //* Still time before and after a sine test (ms).
  static constexpr uint32_t SINE_REST_MS = 1000;

  //* ---- Choosing the source (only while no playback is running) -----------

  //* The earthquake profile, every position multiplied by `scale` (0 < scale <= 1).
  void useProfile(float scale);

  //* A sine test. amplitudeSteps in microsteps, frequencyHz in Hz.
  void useSine(float amplitudeSteps, float frequencyHz, float cycles);

  //* Go back to the first segment (call before each playback).
  void rewind();

  //* ---- Reading it (from the playback task) --------------------------------

  //* Writes the target of the next segment and returns true, or returns false
  //* when the source has no more segments.
  bool next(int32_t &targetSteps);

  //* How many segments the source has in total, and how many were read so far.
  uint32_t segmentCount() const { return segmentCount_; }
  uint32_t segmentsRead() const { return index_; }

  //* ---- Facts about the compiled-in earthquake profile --------------------
  //* (motion_profile.h is only included by the .cpp, so the 46 kB table of
  //* numbers is compiled into the firmware exactly once.)

  static const char *profileName();       //* e.g. "elcentro_NS_0.6g_hp0.3"
  static uint32_t profileSegmentCount();  //* length in ms
  static uint32_t profileCrc32();         //* checksum, to compare with the laptop's copy
  static int32_t profileMinSteps();       //* furthest point left of the start (negative)
  static int32_t profileMaxSteps();       //* furthest point right of the start

 private:
  enum class Kind : uint8_t { Profile, Sine };

  int32_t nextProfileTarget();
  int32_t nextSineTarget();

  //* Smooth 0 -> 1 curve ("quintic smoothstep") for x in [0, 1]; flat at both
  //* ends, so the speed AND acceleration of the envelope start and end at 0.
  static float smoothstep(float x);

  Kind kind_ = Kind::Profile;
  uint32_t segmentCount_ = 0;
  uint32_t index_ = 0;  //* next segment to read

  //* Profile
  float scale_ = 1.0f;
  int32_t profileSum_ = 0;  //* running sum of the deltas = unscaled position

  //* Sine
  float sineAmplitudeSteps_ = 0;
  float sineOmega_ = 0;      //* angular frequency, 2 pi f (rad/s)
  float sineRampS_ = 0;      //* duration of the rising (and the falling) envelope (s)
  float sineDurationS_ = 0;  //* duration of the sine itself, without the rest (s)
};
