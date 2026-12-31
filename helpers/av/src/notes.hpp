// While a screen is shown: every ten seconds a line of what it costs, for when somebody says that it is slow. The parent keeps
// them in a file on this computer. They hold numbers, and names of graphics cards and encoders; never those of people, windows or programs.
#pragma once
#include "os.hpp"

// One line. Said nowhere while nothing is shown.
void note(const char* format, ...) AV_FORMAT(1, 2);

// One more is shown, or one less.
void notes_begin();
void notes_end();

// So long the parent took to look at a picture it was told of: what a person feels of its window.
void notes_answered(int64_t us);
