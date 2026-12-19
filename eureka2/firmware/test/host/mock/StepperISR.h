#pragma once
#include "FastAccelStepper.h"
struct StepperQueue { volatile bool ignore_commands; };
extern StepperQueue fas_queue[1];
