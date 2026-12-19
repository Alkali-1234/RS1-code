// Host mock: a raw step queue executed in simulated time (sim::ticks).
#pragma once
#include <cstdint>
#include <deque>
#include <vector>
#define TICKS_PER_S 16000000L
#define MIN_CMD_TICKS (TICKS_PER_S / 5000)
#define QUEUE_LEN 32
struct stepper_command_s { uint16_t ticks; uint8_t steps; bool count_up; };
enum class AqeResultCode : int8_t { OK = 0, QueueFull = 1, ErrorTicksTooLow = -1 };
#define AQE_OK AqeResultCode::OK
static inline bool aqeRetry(AqeResultCode c) { return (int8_t)c > 0; }
enum MoveResultCode { MOVE_OK = 0 };
namespace sim { extern uint64_t ticks; }

struct StepEvent { uint64_t t; bool up; };
struct DirEvent { uint64_t t; bool up; };

class FastAccelStepper {
 public:
  struct Entry { stepper_command_s c; };
  std::deque<Entry> q;
  bool running = false;
  uint64_t curStart = 0;     // start time of q.front() when running
  uint32_t curDone = 0;      // steps of q.front() already executed
  int32_t pos = 0, queueEndPos = 0;
  bool dirUp = true, queueEndUp = true;
  std::vector<StepEvent> steps;
  std::vector<DirEvent> dirs;
  uint32_t entriesAdded = 0, minCmdViolations = 0;
  bool ignore = false;       // mirrors fas_queue[0].ignore_commands

  static uint32_t dur(const stepper_command_s &c) { return c.steps ? (uint32_t)c.steps * c.ticks : c.ticks; }
  void setDirectionPin(uint8_t, bool, uint16_t) {}
  void setCurrentPosition(int32_t p) { pos = queueEndPos = p; }
  int32_t getCurrentPosition() { return pos; }
  void setSpeedInHz(uint32_t) {}
  void setAcceleration(int32_t) {}
  MoveResultCode moveTo(int32_t t) { pos = queueEndPos = t; return MOVE_OK; }  // instant
  void forceStop();
  void stopMove() {}
  bool isQueueRunning() { return running; }
  bool isRunning() { return running || !q.empty(); }
  uint8_t queueEntries() { return (uint8_t)q.size(); }
  uint32_t ticksInQueue() {
    uint32_t s = 0;
    for (size_t i = running ? 1 : 0; i < q.size(); i++) s += dur(q[i].c);
    return s;
  }
  AqeResultCode addQueueEntry(const stepper_command_s *c, bool start = true);
  void advanceTo(uint64_t t);  // execute entries up to time t
};
class FastAccelStepperEngine {
 public:
  void init() {}
  FastAccelStepper *stepperConnectToPin(uint8_t);
};
