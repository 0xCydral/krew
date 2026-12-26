// Throws broken input at everything that reads bytes from outside: fuzz SECONDS SEED
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>

#include "../src/dave.hpp"
#include "../src/json.hpp"
#include "../src/rtp.hpp"
#include "../src/voice.hpp"

static std::mt19937 rnd;
static uint32_t upto(uint32_t n) { return n ? rnd() % n : 0; }
static Bytes noise(size_t n)
{
    Bytes b(n);
    for (auto& x : b) x = uint8_t(rnd());
    return b;
}
static void bend(Bytes& b)
{
    for (int i = int(upto(4)); i >= 0 && !b.empty(); --i) switch (upto(6)) {
        case 0: b[upto(uint32_t(b.size()))] = uint8_t(rnd()); break;
        case 1: b[upto(uint32_t(b.size()))] ^= uint8_t(1 << upto(8)); break;
        case 2: b.resize(upto(uint32_t(b.size()) + 1)); break;
        case 3: b[upto(uint32_t(b.size()))] = upto(2) ? 0xFF : 0; break;
        case 4: { auto m = noise(upto(9)); b.insert(b.begin() + upto(uint32_t(b.size()) + 1), m.begin(), m.end()); break; }
        case 5: { size_t at = upto(uint32_t(b.size())); b.insert(b.end(), b.begin() + long(at), b.begin() + long(std::min(b.size(), at + upto(40)))); break; }
        }
}

static void json()
{
    static const char* good[] = {R"({"op":4,"d":{"mode":"aead","secret_key":[1,2,255],"dave_protocol_version":1},"seq":12})",
        R"({"do":"play","id":"p","url":"https://x/\u00e9\ud83d\ude00","at":1.5e3,"loop":false,"w":-0})", R"([null,true,[],{},"\\\"\n",-1.25E-7,[[[{"a":[{}]}]]]])"};
    std::string s = good[upto(3)];
    Bytes b(s.begin(), s.end());
    if (upto(8) == 0) b = noise(upto(80));
    if (upto(20) == 0) b.insert(b.begin(), upto(5000), upto(2) ? '[' : '{');
    bend(b);
    Json j;
    std::string t(b.begin(), b.end());
    if (Json::parse(t, j)) {
        for (auto k : {"op", "d", "at", "x"}) { j.str(k); j.num(k); j.integer(k, 1, 0, 5); j.flag(k); j[k]["mode"].text(); }
        quote(t);
    }
}

// Packets whose video payloads look right at first.
static Bytes payload(Codec c)
{
    Bytes b = noise(upto(10) ? upto(60) : upto(1400));
    auto head = [&](std::initializer_list<int> h) { Bytes x; for (int v : h) x.push_back(uint8_t(v)); b.insert(b.begin(), x.begin(), x.end()); };
    switch (c) {
    case Codec::H264:
        switch (upto(5)) {
        case 0: head({0x7C, int(0x80 | 5)}); break;
        case 1: head({0x7C, int(upto(2) ? 0x45 : 5)}); break;
        case 2: head({0x78, 0, int(upto(30)), 0x67, 0x42}); break;
        case 3: head({int(0x60 | upto(32))}); break;
        default: break;
        } break;
    case Codec::H265: head({int(upto(2) ? 98 << 1 : 96 << 1), 1, int(upto(256))}); break;
    case Codec::VP8: head({int(upto(256)), int(upto(256))}); break;
    case Codec::VP9: head({int(upto(256))}); break;
    case Codec::AV1: head({int(upto(256))}); break;
    default: break;
    }
    return b;
}

static void video()
{
    Codec c = kVideoCodecs[upto(5)].codec;
    VideoIn in(c);
    uint16_t seq = uint16_t(rnd());
    uint32_t time = rnd();
    int64_t now = 1000;
    for (int i = int(upto(200)); i > 0; --i) {
        Rtp h;
        h.seq = upto(12) ? seq++ : uint16_t(seq + int(upto(60)) - 30);
        if (upto(300) == 0) h.seq = uint16_t(rnd());
        h.time = time;
        h.marker = upto(4) == 0;
        if (h.marker && upto(5)) time += 3000;
        Bytes b;
        if (c == Codec::H264 && upto(3) == 0) {     // a true picture taken apart, then perhaps bent
            Bytes f{0, 0, 0, 1, 0x67, 1, 2, 3, 0, 0, 1, 0x68, 4, 0, 0, 0, 1, 0x65};
            auto rest = noise(upto(3000));
            f.insert(f.end(), rest.begin(), rest.end());
            auto pieces = packetize_h264(f.data(), f.size(), 50 + upto(1200));
            if (!pieces.empty()) b = pieces[upto(uint32_t(pieces.size()))].data;
            if (upto(2)) bend(b);
        }
        else b = payload(c);
        h.size = b.size();
        Bytes exact(b);                               // so that reading past its end is noticed
        in.packet(h, exact.data(), now);
        now += upto(40);
        Frame f;
        for (int k = 0; k < 50 && in.next(f, now); ++k) f = {};
        in.missing(now, int(upto(300)));
        if (upto(30) == 0) in.need_key();
    }
}

static void packets()
{
    Bytes b = noise(upto(120));
    if (b.size() > 16 && upto(3)) {
        b[0] = uint8_t(0x80 | (upto(2) << 4) | (upto(4) ? 0 : upto(16)));
        b[1] = uint8_t(upto(2) ? 120 : 200 + upto(8));
        b[12] = upto(2) ? 0xBE : 0x10;
        b[13] = upto(2) ? 0xDE : 0x00;
        b[14] = 0;
        b[15] = uint8_t(upto(12));
    }
    Bytes copy(b);
    is_rtcp(b.data(), b.size());
    size_t clear = rtp_clear(b.data(), b.size());
    Rtp h;
    if (clear && rtp_parse(b.data(), b.size(), h) && h.at + h.size > b.size()) abort();
    Feedback f;
    rtcp_parse(b.data(), b.size(), f);
    if (f.nacks.size() > 100000) abort();
    static Cipher ciphers[2];
    static bool set = [] {
        uint8_t k[32] = {1};
        return ciphers[0].set("aead_aes256_gcm_rtpsize", k) && ciphers[1].set("aead_xchacha20_poly1305_rtpsize", k);
    }();
    if (!set) abort();
    auto& c = ciphers[upto(2)];
    if (c.open(copy.data(), copy.size(), clear ? clear : 8)) abort();   // nobody has the key
    if (b.size() >= 12) {
        Bytes sealed(b);
        c.seal(sealed, 12);
        size_t n = c.open(sealed.data(), sealed.size(), 12);
        if (n != b.size() || memcmp(sealed.data(), b.data(), n)) { if (b.size() != 12) abort(); }
    }
    static Arrivals a;
    a.packet(uint16_t(rnd()), int64_t(rnd()) * 1000);
    if (a.any() && upto(20) == 0) a.report(1, 2);
}

static void voice()
{
    Voice v(upto(2));
    uint16_t seq = uint16_t(rnd());
    uint32_t time = rnd();
    int64_t now = 1000000;
    float out[2 * 480];
    for (int i = 0; i < 100; ++i) {
        auto b = noise(upto(200));
        if (upto(2)) b = {0xF8, 0xFF, 0xFE};
        if (upto(20) == 0) seq = uint16_t(rnd());
        if (upto(20) == 0) time = rnd();
        v.packet(seq++, time += 960, b.data(), b.size(), now += int64_t(upto(60000)));
        memset(out, 0, sizeof out);
        v.mix(out, 480, 1);
        for (float x : out) if (!(std::abs(x) <= 1)) { printf("a sample of %f\n", double(x)); fflush(stdout); abort(); }
    }
}

static void dave()
{
    static Bytes package;
    Dave d(5, "11", [](int, const std::string&) {}, [](int op, const uint8_t* p, size_t n) { if (op == 26) package.assign(p, p + n); });
    d.joined("22");
    d.begin(1);
    for (int i = 0; i < 20; ++i) {
        Bytes b = upto(2) && !package.empty() ? package : noise(upto(200));
        bend(b);
        if (upto(3) == 0) b.insert(b.begin(), {0, 1, 0, uint8_t(1 + upto(5)), 8, 0, 0, 0, 0, 0, 0, 0, 5});
        switch (upto(6)) {
        case 0: d.external_sender(b.data(), b.size()); break;
        case 1: d.proposals(b.data(), b.size()); break;
        case 2: d.commit(int(upto(3)), b.data(), b.size()); break;
        case 3: d.welcome(int(upto(3)), b.data(), b.size()); break;
        case 4: {
            if (upto(2) && b.size() > 12) b[b.size() - 1] = b[b.size() - 2] = 0xFA, b[b.size() - 3] = uint8_t(upto(uint32_t(b.size())));
            Bytes out;
            d.decrypt("22", upto(2), b.data(), b.size(), out);
            break;
        }
        case 5: d.execute_transition(int(upto(3))); break;
        }
    }
}

int main(int argc, char** argv)
{
    int64_t until = now_ms() + (argc > 1 ? atoi(argv[1]) : 5) * 1000;
    uint32_t seed = argc > 2 ? uint32_t(atoi(argv[2])) : 1;
    const std::pair<const char*, void (*)()> all[] = {{"json", json}, {"packets", packets}, {"video", video}, {"voice", voice}, {"dave", dave}};
    long rounds[5] = {};
    Dave::quiet_log();
    while (now_ms() < until)
        for (int k = 0; k < 5; ++k)
            for (int i = 0; i < (k < 2 ? 200 : k == 4 ? 1 : 5); ++i) {
                rnd.seed(seed += 7919);
                ++rounds[k];
                all[k].second();
            }
    for (int k = 0; k < 5; ++k) printf("%s %ld  ", all[k].first, rounds[k]);
    puts("");
}
