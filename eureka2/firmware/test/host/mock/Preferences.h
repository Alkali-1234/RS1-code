#pragma once
struct Preferences {
  bool begin(const char *, bool) { return true; }
  void end() {}
  bool getBool(const char *, bool d) { return d; }
  float getFloat(const char *, float d) { return d; }
  void putBool(const char *, bool) {}
  void putFloat(const char *, float) {}
};
