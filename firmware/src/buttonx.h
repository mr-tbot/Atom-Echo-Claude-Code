#pragma once
#include <Arduino.h>

enum class ButtonEvent { None, Press, DoublePress, TriplePress, LongPress };

void buttonBegin();
ButtonEvent buttonPoll(); // call from loop
