#include <Arduino.h>
#include <vector>
#include <sensor.h>

class CommandHandler {
  private:
    std::vector<String> _handleArgs(String command) {
      std::vector<String> args = {""};
      for (auto &s : command) {
        if (s == ' ') {
          args.push_back("");
          continue;
        }
        args.back() += s;
      }
      return args;
    }
  public:
    CommandHandler();
    void handleCommand(String command, Sensor& sensor, Preferences &prefs);
};