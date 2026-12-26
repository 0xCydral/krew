// The way of a shared screen from one Krew to another, over a made-up line and in made-up time:
//     direct_sim [SECONDS]             a table for every rate, delay and loss; ends with 1 when one falls short
//     direct_sim sound [SECONDS] [SEED]  the sound beside the pictures, as the ear gets it, on lines that are uneven
//     direct_sim junk SECONDS SEED     broken packets at everything that reads them
// Nothing is encoded: the pictures have the sizes an encoder would give them, and are compared byte by byte.
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <random>
#include <string>
#include <thread>

#include <opus/opus.h>
#include <sodium.h>

#include "../src/direct_line.hpp"
#include "../src/voice.hpp"

using namespace direct;

thread_local int64_t g_now = 0;  // made-up time, 0 for the real one
int64_t now_us()
{
    return g_now ? g_now : std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

namespace {

struct Case {
    double mbit = 20, loss = 0;
    int rtt = 80, seconds = 30, ceiling = 25000000;
    bool bursts = false;       // losses come together, eight at a time
    int dead_from = 0, dead_ms = 0;
    double later_mbit = 0;     // from the middle on
    bool sound = false;
    double drift = 0;          // of their sound's clock, in millionths
    int stall_every = 0, stall_ms = 0;  // now and then nothing comes for so long, and then all at once
    int jitter_ms = 3;
    int swell_ms = 0, swell_secs = 0;  // others use the line too: for so long all takes so much longer, and then not, in turns
};

// Ten seconds that sound like a game with music: held chords, a beat with noise in it, and nothing that repeats soon.
const std::vector<Bytes>& music()
{
    static const std::vector<Bytes> all = [] {
        std::vector<Bytes> out;
        std::mt19937 r(11);
        int err;
        auto enc = opus_encoder_create(48000, 2, OPUS_APPLICATION_AUDIO, &err);
        opus_encoder_ctl(enc, OPUS_SET_BITRATE(320000));
        opus_encoder_ctl(enc, OPUS_SET_VBR_CONSTRAINT(1));
        const double chord[] = {110, 164.8, 220.7, 277.9, 331.1, 443.2, 661.7};
        double low = 0;
        for (int f = 0; f < 500; ++f) {
            float pcm[1920];
            for (int i = 0; i < 960; ++i) {
                double t = (f * 960 + i) / 48000.0, beat = std::fmod(t, 0.47), v = 0;
                for (double hz : chord) v += 0.04 * std::sin(2 * M_PI * hz * t * (1 + 0.0007 * std::sin(t)));
                double noise = double(r() % 2001) / 1000 - 1;
                low += 0.3 * (noise - low);
                v += 0.3 * std::exp(-beat * 30) * noise + 0.03 * low;
                pcm[2 * i] = pcm[2 * i + 1] = float(v);
            }
            Bytes b(kMostSound);
            b.resize(size_t(opus_encode_float(enc, pcm, 960, b.data(), int(kMostSound))));
            out.push_back(std::move(b));
        }
        opus_encoder_destroy(enc);
        return out;
    }();
    return all;
}

struct Result {
    double rate = 0, whole = 0, delay = 0, hold = 0, queue = 0, repaired = 0;
    int freezes = 0, frozen = 0, first = 0;
    uint64_t wrong = 0, given_up = 0;
    Voice::Counts ear;
    int silent = 0;        // hundredths of a second in which nothing was heard
    double held = 0;       // how much sound waited, on average, ms
};

// Bits a second, a queue of 300 ms, a delay with a little jitter, and loss.
struct Wire {
    double mbit, loss;
    int64_t delay;
    bool bursts;
    std::mt19937& r;
    double busy = 0;
    int run = 0;
    std::multimap<int64_t, Bytes> way;
    int jitter = 3000;
    int64_t stall_every = 0, stall = 0, swell = 0, swell_us = 0;
    double queued(int64_t now) const { return std::max(0.0, busy - double(now)); }
    void put(Bytes b, int64_t now, bool dead)
    {
        busy = std::max(busy, double(now));
        if (busy - double(now) > 300000) return;
        busy += double(b.size() + 28) * 8 / mbit;
        double chance = double(r() % 1000000) / 1e6;
        if (bursts) {
            if (run) {
                --run;
                return;
            }
            if (chance < loss / 8) {
                run = 7;
                return;
            }
        }
        else if (chance < loss) return;
        int64_t there = int64_t(busy) + delay + int64_t(r() % uint32_t(jitter));
        // A queue of somebody else's fills and empties in a third of a second, and packets do not overtake each other.
        if (swell_us) {
            int64_t in = now % (2 * swell_us), rise = 333000;
            there += in < swell_us ? swell * std::min(in, rise) / rise : swell * std::max<int64_t>(0, rise - (in - swell_us)) / rise;
        }
        // While the line stands still everything waits, and comes in one go when it is over.
        if (stall_every && there % stall_every < stall) there += stall - there % stall_every;
        if (!dead) way.emplace(there, std::move(b));
    }
};

Result run(const Case& c, unsigned seed)
{
    std::mt19937 r(seed);
    uint8_t k1[32] = {1}, k2[32] = {2};
    Session a(7, k1, k2), b(7, k2, k1);
    Outlet out(c.ceiling);
    Inlet in;
    Gauge gauge;
    Arrivals arrivals;
    Wire up{c.mbit, c.loss, c.rtt * 500, c.bursts, r, 0, 0, {}, c.jitter_ms * 1000, c.stall_every * 1000ll, c.stall_ms * 1000ll, c.swell_ms * 1000ll, c.swell_secs * 1000000ll}, down{50, c.loss, c.rtt * 500, false, r, 0, 0, {}};
    Voice ear(true);
    Voice::Counts ear_before;
    int64_t spoken = 0, listened = 0;
    double sound_held = 0;
    int sound_looks = 0;
    std::map<uint32_t, std::pair<size_t, uint8_t>> made;
    Result x;
    uint32_t number = 0;
    int64_t start = 1000000000, last_key = 0, frame = 0, tick = 0, ping = 0, told = 0;
    double debt = 0, rate = 0, holds = 0, delays = 0, queues = 0;
    int rtt = 80, counted = 0, samples = 0;
    uint64_t pictures_before = 0, sent_after = 0, freezes_before = 0;
    int64_t frozen_before = 0;
    bool key = false;
    const int64_t settle = 8000000, end = int64_t(c.seconds) * 1000000;
    auto say = [&](Session& s, Wire& w, const Bytes& plain, int64_t now, bool dead) {
        uint16_t n;
        Bytes p = s.seal(plain, n);
        size_t size = p.size();
        w.put(std::move(p), now, dead);
        return std::pair(n, size);
    };
    for (int64_t t = 0; t < end; t += 500) {
        int64_t now = start + t;
        bool dead = c.dead_ms && t >= c.dead_from * 1000000ll && t < c.dead_from * 1000000ll + c.dead_ms * 1000ll;
        if (c.later_mbit > 0 && t >= end / 2) up.mbit = c.later_mbit;
        if (t == settle) {
            pictures_before = in.told().pictures;
            freezes_before = uint64_t(in.told().freezes);
            frozen_before = in.told().frozen_ms;
        }
        if (c.sound) {
            g_now = now;
            while (double(spoken) * 20000 * (1 + c.drift / 1e6) <= double(t)) {
                out.sound(music()[size_t(spoken) % music().size()], now - 20000, now);
                ++spoken;
            }
            Inlet::Sound s;
            while (in.next_sound(s, now)) ear.packet(s.number, uint32_t(s.at_us * 48 / 1000), s.opus.data(), s.opus.size(), now);
            if (t == settle) ear_before = ear.counts();
            if (t >= listened) {
                listened += 10000;
                float heard[960] = {};
                ear.mix(heard, 480, 1);
                if (t >= settle) {
                    x.silent += std::all_of(heard, heard + 960, [](float v) { return std::abs(v) < 1e-5f; });
                    sound_held += ear.held_ms(), ++sound_looks;
                }
            }
        }
        key |= out.take_wants_key();
        if (t >= frame) {
            frame += 16667;
            rate = std::min(out.encoder_bps(), c.ceiling);
            double most = rate / 8 / 60;
            auto p = std::make_shared<Picture>();
            ++number;
            p->at_us = now;
            p->key = key && now - last_key > 300000;
            double size = most * (0.7 + double(r() % 600) / 1000);
            if (p->key) {
                size = std::max(size * 5, 60000.0);
                key = false;
                last_key = now;
            }
            if (debt > 0 && !p->key) size *= 0.7;
            debt = std::max(0.0, debt + size - most);
            p->data.assign(std::max<size_t>(size_t(size), 40), uint8_t(number * 31));
            made[number] = {p->data.size(), uint8_t(number * 31)};
            out.picture(p, now);
        }
        Bytes plain;
        for (int i = 0; i < 40 && out.take(plain, now); ++i) {
            auto [n, size] = say(a, up, plain, now, dead);
            out.sent(n, size, now);
            if (t >= settle) sent_after += size + 28;
        }
        while (!up.way.empty() && up.way.begin()->first <= now) {
            Bytes p = std::move(up.way.begin()->second);
            up.way.erase(up.way.begin());
            uint64_t n;
            if (!b.open(p.data(), p.size(), plain, n)) {
                ++x.wrong;
                continue;
            }
            gauge.packet(n);
            arrivals.packet(uint16_t(n), now);
            if (plain[0] == kPicture) in.piece(plain.data(), plain.size(), now);
            else if (plain[0] == kSound) in.sound(plain.data(), plain.size(), now);
            else if (plain[0] == kPong) rtt += (int(now / 1000 - int64_t(be32(&plain[1]))) - rtt) / 4;
        }
        Frame f;
        Codec codec;
        while (in.next(f, codec, now)) {
            // The number is not told, so any of the pictures of that size and filling will do.
            uint8_t v = f.data[0];
            bool good = std::all_of(f.data.begin(), f.data.end(), [&](uint8_t y) { return y == v; });
            if (!good) ++x.wrong;
            if (!x.first) x.first = int(t / 1000);
            if (t >= settle) delays += double(in.told().delay_us), ++counted;
        }
        if (t >= tick) {
            tick += 5000;
            auto m = in.missing(now);
            for (size_t at = 0; at < m.size(); at += 180) {
                Bytes q{kAgain};
                for (size_t i = at; i < std::min(m.size(), at + 180); ++i) {
                    q.resize(q.size() + 6);
                    put32(&q[q.size() - 6], m[i].first);
                    put16(&q[q.size() - 2], m[i].second);
                }
                say(b, down, q, now, dead);
            }
            if (auto quiet = in.missing_sounds(now); !quiet.empty()) {
                Bytes q(1 + 2 * quiet.size());
                q[0] = kSoundAgain;
                for (size_t i = 0; i < quiet.size(); ++i) put16(&q[1 + 2 * i], quiet[i]);
                say(b, down, q, now, dead);
            }
            if (in.take_wants_key(now)) say(b, down, {kKey, uint8_t(in.waiting())}, now, dead);
        }
        if (t >= told && arrivals.any()) {
            told = t + 50000;
            Bytes q = arrivals.report(1, 2, 490);
            q.insert(q.begin(), kArrivals);
            say(b, down, q, now, dead);
        }
        if (t >= ping) {
            ping = t + 200000;
            double loss = gauge.tick();
            in.line(rtt, loss);
            Bytes q(9);
            q[0] = kPing;
            put32(&q[1], uint32_t(now / 1000));
            put16(&q[5], uint16_t(rtt));
            put16(&q[7], uint16_t(loss * 10000));
            say(b, down, q, now, dead);
        }
        while (!down.way.empty() && down.way.begin()->first <= now) {
            Bytes p = std::move(down.way.begin()->second);
            down.way.erase(down.way.begin());
            uint64_t n;
            if (!a.open(p.data(), p.size(), plain, n)) {
                ++x.wrong;
                continue;
            }
            const uint8_t* q = plain.data() + 1;
            if (plain[0] == kArrivals) out.arrivals(q, plain.size() - 1, now);
            else if (plain[0] == kAgain) out.again(q, plain.size() - 1, now);
            else if (plain[0] == kSoundAgain) out.sound_again(q, plain.size() - 1);
            else if (plain[0] == kKey) out.key_wanted(q[0], now);
            else if (plain[0] == kPing) {
                out.line(be16(q + 4), be16(q + 6) / 1e4, now);
                Bytes pong(plain.begin(), plain.begin() + 5);
                pong[0] = kPong;
                auto [m, size] = say(a, up, pong, now, dead);
                out.sent(m, size, now);
            }
        }
        if (getenv("TRACE") && c.dead_ms && t > c.dead_from * 1000000ll - 200000 && t < c.dead_from * 1000000ll + 4000000 && t % 100000 == 0)
            printf("%d ms: target %d queue %d rtt %d hold %d pictures %d freezes %d frozen %d wait %d asked %d\n", int(t / 1000), out.target_bps() / 1000, out.queue_ms(), rtt, in.hold_ms(),
                   int(in.told().pictures), in.told().freezes, int(in.told().frozen_ms), in.waiting(), int(in.told().asked));
        if (t >= settle) holds += in.hold_ms(), queues += up.queued(now) / 1000, ++samples;
    }
    double secs = double(end - settle) / 1e6;
    x.rate = double(sent_after) * 8 / secs / 1e6;
    x.whole = double(in.told().pictures - pictures_before) / secs;
    x.freezes = in.told().freezes - int(freezes_before);
    x.frozen = int(in.told().frozen_ms - frozen_before);
    x.delay = counted ? delays / counted / 1000 : 0;
    x.hold = holds / samples;
    x.queue = queues / samples;
    x.repaired = double(in.told().repaired);
    x.given_up = in.told().given_up;
    if (c.sound) {
        auto n = ear.counts();
        x.ear = {n.made_up - ear_before.made_up, n.repaired - ear_before.repaired, n.stretched - ear_before.stretched, n.dropped - ear_before.dropped};
        x.held = sound_held / sound_looks;
        g_now = 0;
    }
    if (getenv("TRACE")) printf("asked %d again %d given up %d\n", int(in.told().asked), int(out.sent_again()), int(x.given_up));
    return x;
}

int table(int seconds)
{
    struct Row {
        std::string name;
        Case c;
        Result x;
        double least;  // pictures a second that must come whole
        double use;    // and how much of the line must be used, 0 for not asked
    };
    std::vector<Row> rows;
    auto add = [&](std::string name, Case c, double least, double use) {
        c.seconds = seconds;
        rows.push_back({std::move(name), c, {}, least, use});
    };
    for (double mbit : {10., 20., 40.})
        for (int rtt : {40, 80, 130})
            for (double loss : {0., 0.02, 0.06}) add("", {mbit, loss, rtt}, 58, 0.55);
    // As much as there is on a very good line.
    for (int rtt : {20, 80})
        for (double loss : {0., 0.02}) add("", {80, loss, rtt, 0, kMostDirect}, 58, 0.7);
    add("in bursts", {20, 0.02, 80, 0, 25000000, true}, 57, 0.5);
    add("in bursts", {20, 0.06, 130, 0, 25000000, true}, 52, 0.4);
    add("20 to 8 Mbit", {20, 0, 80, 0, 25000000, false, 0, 0, 8}, 56, 0);
    add("dead 400 ms", {20, 0, 80, 0, 25000000, false, 15, 400}, 56, 0);
    std::vector<std::thread> all;
    for (auto& row : rows) all.emplace_back([&row] { row.x = run(row.c, 5); });
    for (auto& t : all) t.join();
    printf("| line | rtt | loss | sent Mbit/s | whole a second | freezes | frozen ms | delay ms | held ms | queue ms | first ms | |\n");
    printf("|---|---|---|---|---|---|---|---|---|---|---|---|\n");
    int bad = 0;
    for (auto& [name, c, x, least, use] : rows) {
        double room = std::min(c.mbit, c.ceiling / 1e6);
        bool good = x.wrong == 0 && x.whole >= least && x.rate >= use * room;
        bad += !good;
        printf("| %.0f | %d | %.0f %% %s | %.1f | %.1f | %d | %d | %.0f | %.0f | %.0f | %d | %s |\n", c.mbit, c.rtt, c.loss * 100, name.c_str(), x.rate,
               x.whole, x.freezes, x.frozen, x.delay, x.hold, x.queue, x.first, good ? "" : x.wrong ? "WRONG" : "SHORT");
    }
    return bad;
}

// What the ear gets of the sound: packets made up or thrown away, and silence, in a minute.
int sounds(int seconds, unsigned seed)
{
    struct Row {
        const char* name;
        Case c;
        double most;  // faults a minute
        Result x;
    };
    std::vector<Row> rows{
        {"calm", {20, 0, 40}, 0, {}},
        {"a long way", {20, 0, 130}, 0, {}},
        {"1 % lost", {20, 0.01, 40}, 1, {}},
        {"3 % lost", {20, 0.03, 80}, 3, {}},
        {"in bursts", {.mbit = 20, .loss = 0.02, .rtt = 60, .bursts = true}, 4, {}},
        {"15 ms uneven", {.mbit = 20, .rtt = 40, .jitter_ms = 15}, 0, {}},
        {"40 ms uneven", {.mbit = 20, .rtt = 40, .jitter_ms = 40}, 1, {}},
        {"stands still 60 ms every 3 s", {.mbit = 20, .rtt = 40, .stall_every = 3000, .stall_ms = 60}, 1, {}},
        {"stands still 120 ms every 5 s", {.mbit = 20, .rtt = 40, .stall_every = 5000, .stall_ms = 120}, 2, {}},
        // Once, when it happens: for a moment more stands in the line's own queue than is held here.
        {"20 to 8 Mbit", {.mbit = 20, .rtt = 40, .later_mbit = 8}, 16, {}},
        {"80 Mbit, all of it", {.mbit = 80, .rtt = 30, .ceiling = kMostDirect}, 0, {}},
        {"others use it: 40 ms for 8 s", {.mbit = 20, .rtt = 40, .swell_ms = 40, .swell_secs = 8}, 1, {}},
        {"others use it: 80 ms for 12 s", {.mbit = 20, .rtt = 40, .swell_ms = 80, .swell_secs = 12}, 2, {}},
        {"others use it: 150 ms for 12 s", {.mbit = 20, .rtt = 40, .swell_ms = 150, .swell_secs = 12}, 6, {}},
        {"their clock 200 ppm slower", {.mbit = 20, .rtt = 40, .drift = 200}, 1, {}},
        {"their clock 200 ppm faster", {.mbit = 20, .rtt = 40, .drift = -200}, 1, {}},
    };
    music();
    std::vector<std::thread> all;
    for (auto& row : rows) {
        row.c.seconds = seconds;
        row.c.sound = true;
        all.emplace_back([&row, seed] { row.x = run(row.c, seed); });
    }
    for (auto& t : all) t.join();
    printf("| line | made up | brought back | thrown away | silent ms | stretched | sound held ms | picture held ms | in a minute |\n|---|---|---|---|---|---|---|---|---|\n");
    int bad = 0;
    for (auto& [name, c, most, x] : rows) {
        double faults = (x.ear.made_up + x.ear.dropped + x.silent / 2.0) * 60 / (seconds - 8);
        bool good = faults <= most;
        bad += !good;
        printf("| %s | %d | %d | %d | %d | %d | %.0f | %.0f | %.1f %s |\n", name, x.ear.made_up, x.ear.repaired, x.ear.dropped, x.silent * 10, x.ear.stretched, x.held, x.hold, faults, good ? "" : "BAD");
    }
    return bad;
}

void junk(int seconds, unsigned seed)
{
    std::mt19937 r(seed);
    auto upto = [&](uint32_t n) { return n ? uint32_t(r() % n) : 0; };
    int64_t until = now_us() + seconds * 1000000ll;
    long rounds = 0;
    uint8_t k1[32] = {1}, k2[32] = {2};
    while (now_us() < until) {
        ++rounds;
        Inlet in;
        Outlet out(20000000);
        Session s(9, k1, k2);
        int64_t now = 5000000;
        uint32_t number = 0;
        for (int i = 0; i < 400; ++i) {
            now += upto(9000);
            size_t size = 1 + upto(upto(5) ? 6000 : 200000);
            auto p = std::make_shared<Picture>();
            ++number;
            p->at_us = now;
            p->key = upto(20) == 0 || i == 0;
            p->data.assign(size, uint8_t(i));
            out.line(int(upto(3000)), upto(100) / 100.0, now);
            out.picture(p, now);
            Bytes b;
            while (out.take(b, now)) {
                out.sent(uint16_t(r()), b.size(), now);
                for (int k = int(upto(3)) - 1; k > 0; --k) b[upto(uint32_t(b.size()))] = uint8_t(r());
                if (upto(40) == 0) b.resize(upto(uint32_t(b.size()) + 1));
                if (upto(400) == 0) b.assign(upto(1200), uint8_t(r()));
                Bytes exact(b);
                in.piece(exact.data(), exact.size(), now);
                now += 300;
            }
            in.line(int(upto(3000)), 0.05);
            Bytes ask;
            for (auto [n, k] : in.missing(now)) {
                ask.resize(ask.size() + 6);
                put32(&ask[ask.size() - 6], n);
                put16(&ask[ask.size() - 2], k);
            }
            if (upto(4) == 0)
                for (auto& v : ask) v = uint8_t(r());
            out.again(ask.data(), ask.size(), now);
            Bytes noise(upto(200));
            for (auto& v : noise) v = uint8_t(r());
            out.arrivals(noise.data(), noise.size(), now);
            Bytes plain;
            uint64_t n;
            if (noise.size() > 4) memcpy(noise.data(), "KD\4\1", 4);
            Bytes exact(noise);
            if (s.open(exact.data(), exact.size(), plain, n)) abort();
            Frame f;
            Codec codec;
            for (int k = 0; k < 500 && in.next(f, codec, now); ++k)
                if (f.data.empty() || f.data.size() > kMostPicture) abort();
            in.take_wants_key(now);
        }
    }
    printf("%ld rounds\n", rounds);
}

} // namespace

int main(int argc, char** argv)
{
    if (sodium_init() < 0) return 1;
    if (argc > 2 && !strcmp(argv[1], "junk")) {
        junk(atoi(argv[2]), argc > 3 ? unsigned(atoi(argv[3])) : 1);
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "sound")) return sounds(argc > 2 ? atoi(argv[2]) : 68, argc > 3 ? unsigned(atoi(argv[3])) : 5) != 0;
    return table(argc > 1 ? atoi(argv[1]) : 40) != 0;
}
