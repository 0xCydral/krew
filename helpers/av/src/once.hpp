// Each sound once in what a share sends.
//
// Programs that treat or mix sound (for a headset, an equaliser, a virtual cable) take what the others play on one output and
// play it again on another. A share that takes every program's sound would then send the call's voices back to those who speak,
// and the game twice, a little apart. Which program does that cannot be known by its name, but it can be heard.
//
// Only one that plays on another output than what it might repeat is looked at: nobody can play again what goes to an output
// on that very output. So a game beside Krew on the same speakers is never doubted, whatever is said in it.
#pragma once
#include "doubled.hpp"

#include <string>
#include <vector>

// Of one program whose sound a share takes. The thread that mixes the share has it alone.
struct Repeats {
    enum class Of { Nothing, Call, Other } of = Of::Nothing;  // what it plays again; then it is left out
    Doubled call, others;
    bool may_call = false, may_others = false;  // where it plays, it could
    int waits = 0, looks = 0, clean = 0;
    float gain = 1;
};

struct Part {
    Repeats* repeats;
    std::vector<std::string> outputs;  // on which it plays now
    std::vector<float> pcm;            // stereo, its next turn
};

// Takes out of `parts` what is only a repetition. `voices` is what the call plays at that time, on the outputs `ours`.
void each_once(std::vector<Part>& parts, const std::vector<float>& voices, const std::vector<std::string>& ours);
