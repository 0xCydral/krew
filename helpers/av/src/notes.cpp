#include "notes.hpp"

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdarg>
#include <ctime>
#include <mutex>
#include <thread>

#include "json.hpp"
#include "util.hpp"

namespace {

constexpr int kEvery = 10;  // seconds

std::mutex m;
std::condition_variable wake;
std::atomic<int> shown{0};
int turn = 0;  // which time something is shown, so that the thread of the last one ends
std::atomic<int64_t> answers{0}, answered_us{0}, slowest_us{0};

void note_load(int mine)
{
    name_thread("av-notes");
    note("begins: %s", computer_told().c_str());
    load_told();  // from here on
    answers = answered_us = slowest_us = 0;
    std::unique_lock lock(m);
    while (!wake.wait_for(lock, std::chrono::seconds(kEvery), [=] { return shown == 0 || turn != mine; })) {
        lock.unlock();
        int64_t n = answers.exchange(0), all = answered_us.exchange(0), most = slowest_us.exchange(0);
        std::string window = "no picture for the window";
        if (n) {
            char b[120];
            snprintf(b, sizeof b, "the window took %.1f ms for a picture (at most %.0f, %lld of them)", double(all) / double(n) / 1e3, double(most) / 1e3, (long long)n);
            window = b;
        }
        note("%s; %s", window.c_str(), load_told().c_str());
        lock.lock();
    }
}

} // namespace

void note(const char* format, ...)
{
    if (!shown && !logging()) return;
    char line[900];
    time_t now = time(nullptr);
    size_t at = strftime(line, sizeof line, "%H:%M:%S ", localtime(&now));
    va_list args;
    va_start(args, format);
    vsnprintf(line + at, sizeof line - at, format, args);
    va_end(args);
    say("%s", line + at);
    if (shown) emit(Obj().s("on", "note").s("text", line).done());
}

void notes_begin()
{
    std::lock_guard lock(m);
    if (shown++) return;
    std::thread(note_load, ++turn).detach();
    wake.notify_all();
}

void notes_end()
{
    std::lock_guard lock(m);
    if (shown > 0) --shown;
    wake.notify_all();
}

void notes_answered(int64_t us)
{
    ++answers;
    answered_us += us;
    for (int64_t was = slowest_us; us > was && !slowest_us.compare_exchange_weak(was, us);) {}
}
