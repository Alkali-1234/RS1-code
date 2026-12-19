// Host mock of the Arduino/ESP32/FreeRTOS bits main.cpp uses (test only).
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <string>
using std::min;

#define PI 3.14159265358979f
#define HIGH 1
#define LOW 0
#define OUTPUT 1
#define INPUT_PULLUP 2
template <class T, class L, class H>
T constrain(T x, L lo, H hi) { return x < lo ? (T)lo : (x > hi ? (T)hi : x); }

namespace sim {
extern uint64_t ticks;           // 16 MHz simulated clock
void delayTaskMs(uint32_t ms);   // provided by the test
}
inline uint32_t micros() { return (uint32_t)(sim::ticks / 16); }
inline void delay(uint32_t) {}
inline void delayMicroseconds(uint32_t) {}
inline void pinMode(uint8_t, uint8_t) {}
void digitalWrite(uint8_t pin, uint8_t v);  // provided by the test
int digitalRead(uint8_t pin);               // provided by the test

struct HardwareSerial {
  std::string out, in;
  void setTxBufferSize(size_t) {}
  void begin(unsigned long) {}
  int available() { return (int)in.size(); }
  int read() { int c = (unsigned char)in[0]; in.erase(0, 1); return c; }
  int availableForWrite() { return 1 << 20; }
  size_t write(const uint8_t *b, size_t n) { out.append((const char *)b, n); return n; }
  void println(const char *s) { out += s; out += '\n'; }
  int printf(const char *fmt, ...) {
    char buf[512];
    va_list ap; va_start(ap, fmt); int n = vsnprintf(buf, sizeof buf, fmt, ap); va_end(ap);
    out += buf; return n;
  }
};
extern HardwareSerial Serial;

// ---- FreeRTOS ----
typedef struct MockQueue *QueueHandle_t;
typedef void *SemaphoreHandle_t;
typedef int BaseType_t;
#define pdTRUE 1
#define pdFALSE 0
#define portMAX_DELAY 0xffffffffu
#define pdMS_TO_TICKS(ms) (ms)
struct MockQueue { size_t item, cap; std::deque<std::string> q; };
inline QueueHandle_t xQueueCreate(size_t cap, size_t item) { return new MockQueue{item, cap, {}}; }
inline BaseType_t xQueueSend(QueueHandle_t h, const void *p, uint32_t) {
  if (h->q.size() >= h->cap) return pdFALSE;
  h->q.emplace_back((const char *)p, h->item); return pdTRUE;
}
inline BaseType_t xQueueReceive(QueueHandle_t h, void *p, uint32_t) {
  if (h->q.empty()) return pdFALSE;
  memcpy(p, h->q.front().data(), h->item); h->q.pop_front(); return pdTRUE;
}
inline SemaphoreHandle_t xSemaphoreCreateMutex() { return (void *)1; }
inline BaseType_t xSemaphoreTake(SemaphoreHandle_t, uint32_t) { return pdTRUE; }
inline BaseType_t xSemaphoreGive(SemaphoreHandle_t) { return pdTRUE; }
inline BaseType_t xTaskCreatePinnedToCore(void (*)(void *), const char *, uint32_t, void *, int, void *, int) { return pdTRUE; }
inline void vTaskDelay(uint32_t ms) { sim::delayTaskMs(ms); }
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
inline void portENTER_CRITICAL(portMUX_TYPE *) {}
inline void portEXIT_CRITICAL(portMUX_TYPE *) {}
