#include "once.hpp"

#include "util.hpp"

#include <algorithm>

namespace {

constexpr int kTurns = 12;         // so many turns of 20 ms between two looks at one program
constexpr int kClean = 40;         // looks without a repetition until it is heard again: some 20 seconds
constexpr double kLater = 4;       // ms; what plays again comes later than what it repeats
constexpr float kFade = 1.0f / 960;  // out or in within 20 ms

// Whether what plays on `a` may be what goes to `b`, played again.
bool elsewhere(const std::vector<std::string>& a, const std::vector<std::string>& b)
{
    if (a.empty() || b.empty()) return false;
    return std::none_of(a.begin(), a.end(), [&](auto& x) { return std::find(b.begin(), b.end(), x) != b.end(); });
}

void let_in(Repeats& r)
{
    r.of = Repeats::Of::Nothing;
    r.clean = 0;
    r.call.forget();
    r.others.forget();
}

void look_at(std::vector<Part>& parts, Repeats& r)
{
    // It plays where the call plays by now, so it cannot play that again.
    if (r.of == Repeats::Of::Call && !r.may_call) {
        if (++r.clean >= kClean / 4) let_in(r);
        return;
    }
    // The voices more often than the rest: they are what one hears first. But one left out for another's sake is looked at for
    // that every other time, also when the other one has ended: only so it is ever heard again.
    bool call = r.may_call && (r.of == Repeats::Of::Other ? r.looks++ % 2 == 0 : !r.may_others || r.looks++ % 4 != 3);
    Doubled& d = call ? r.call : r.others;
    if (!d.due()) return;
    bool again = d.look(d.take()) && d.delay_ms() > kLater;
    auto what = call ? Repeats::Of::Call : Repeats::Of::Other;
    if (again) {
        r.clean = 0;
        if (r.of == Repeats::Of::Call || r.of == what) return;
        say("desktop sound: a program plays %s again, %.0f ms later: left out", call ? "the call" : "another one", d.delay_ms());
        r.of = what;
        // Of two that play the same, the one with the call in it is the one to leave out.
        if (call)
            for (auto& p : parts)
                if (p.repeats->of == Repeats::Of::Other) let_in(*p.repeats);
        return;
    }
    // Left out because of another one that is silent now, it may well be the only one left to hear.
    if (r.of == what && (call ? d.judged() : d.heard()) && ++r.clean >= (call ? kClean : kClean / 4)) {
        say("desktop sound: a program plays nothing again any more");
        let_in(r);
    }
}

} // namespace

void each_once(std::vector<Part>& parts, const std::vector<float>& voices, const std::vector<std::string>& ours)
{
    Repeats* next = nullptr;
    std::vector<float> rest, silence;
    for (auto& p : parts) {
        auto& r = *p.repeats;
        rest.assign(p.pcm.size(), 0);
        silence.assign(p.pcm.size(), 0);
        bool others = false, call = elsewhere(p.outputs, ours) && voices.size() == p.pcm.size();
        for (auto& o : parts) {
            if (&o == &p || o.repeats->of != Repeats::Of::Nothing || !elsewhere(p.outputs, o.outputs) || o.pcm.size() != rest.size()) continue;
            others = true;
            for (size_t i = 0; i < rest.size(); ++i) rest[i] += o.pcm[i];
        }
        if (!call && !others) {
            // One that stopped for a moment plays nowhere: that says nothing about it.
            if (r.of != Repeats::Of::Nothing && !p.outputs.empty()) let_in(r);
            continue;
        }
        r.may_call = call;
        r.may_others = others;
        int frames = int(p.pcm.size() / 2);
        r.call.hear(call ? voices.data() : silence.data(), p.pcm.data(), frames);
        r.others.hear(rest.data(), p.pcm.data(), frames);
        // One look in a turn at the most, so that the sound never waits long.
        if (++r.waits >= kTurns && (!next || r.waits > next->waits)) next = &r;
    }
    if (next) {
        next->waits = 0;
        look_at(parts, *next);
    }
    for (auto& p : parts) {
        float& g = p.repeats->gain;
        float to = p.repeats->of == Repeats::Of::Nothing ? 1.0f : 0.0f;
        if (g == 1 && to == 1) continue;
        for (size_t i = 0; i + 1 < p.pcm.size(); i += 2) {
            g = to > g ? std::min(to, g + kFade) : std::max(to, g - kFade);
            p.pcm[i] *= g;
            p.pcm[i + 1] *= g;
        }
    }
}
