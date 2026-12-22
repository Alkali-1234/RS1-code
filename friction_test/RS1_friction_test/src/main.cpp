#include <Arduino.h>
#include <sensor.h>
#include <command_handler.h>
#include <Preferences.h>

#define DOUT_PIN 25
#define CLK_PIN 26
#define GRAVITY 9.78

Sensor sensor(DOUT_PIN, CLK_PIN, GRAVITY);
CommandHandler commandHandler;

SemaphoreHandle_t sensorMutex;
SemaphoreHandle_t prefsMutex;

Preferences prefs;

void commandTask([[maybe_unused]] void *pvParameters) {
  for (;;) {
    if (Serial.available() > 0) {
      String command = Serial.readStringUntil('\n');
      command.trim();
      if (xSemaphoreTake(sensorMutex, portMAX_DELAY) == pdTRUE && xSemaphoreTake(prefsMutex, portMAX_DELAY) == pdTRUE) {
        commandHandler.handleCommand(command, sensor, prefs);
        xSemaphoreGive(sensorMutex);
        xSemaphoreGive(prefsMutex);
      }
    }
    vTaskDelay(pdMS_TO_TICKS(10));
  }
}

void setup()
{
  Serial.begin(115200);
  sensor.begin();
  prefs.begin("default", false);
  Serial.println("HK711");
  sensorMutex = xSemaphoreCreateMutex();
  prefsMutex = xSemaphoreCreateMutex();
  xTaskCreatePinnedToCore(
    commandTask,
    "Command Handler",
    4096,
    NULL,
    1,
    NULL,
    0
  );
  sensor.loadValues(prefs);
}

void loop()
{
  float_t force = 0;
  if (xSemaphoreTake(sensorMutex, portMAX_DELAY) == pdTRUE) {
    force = sensor.read();
    xSemaphoreGive(sensorMutex);
  }
  Serial.printf("%.3f Newtons\n", force);
}