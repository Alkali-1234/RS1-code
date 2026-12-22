#include "command_handler.h"
#include <string>

CommandHandler::CommandHandler()
{
}

void CommandHandler::handleCommand(String command, Sensor &sensor, Preferences &prefs)
{
  std::vector<String> args = _handleArgs(command);
  if (args[0] == "tare") {
    int8_t samples = args[1].toInt();
    sensor.tare(samples);
  }
  if (args[0] == "cali" || args[0] == "calibrate") {
    int8_t samples = args[1].toInt();
    float_t mass = args[2].toFloat();
    sensor.calibrate(samples, mass);
  }
  if (args[0] == "save") {
    sensor.saveValues(prefs);
  }
  
}
