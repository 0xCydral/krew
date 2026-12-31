#include "direct.hpp"

#include <algorithm>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <thread>

#include <sodium.h>

#include "json.hpp"
#include "notes.hpp"
#include "video.hpp"

namespace direct {

namespace {

constexpr uint8_t kVersion = 1;
enum Type : uint8_t { kHello = 1, kJoin = 2, kAccept = 3 };  // and kSealedType

constexpr int64_t kSecond = 1000000;
constexpr int64_t kHelloEvery = 2 * kSecond;
constexpr int64_t kPeerGone = 10 * kSecond;
// Who has not answered so many hellos is greeted only every so many turns: each goes to all the ports.
constexpr int kEager = 5;
constexpr int64_t kOldKeyMs = 10000;

// The viewer's side.
constexpr int64_t kQuiet = 600000;         // silent this long: Discord's pictures are asked for as well
constexpr int64_t kSilent = 1500000;       // and this long: it is over
constexpr int64_t kGoodAgain = 10 * kSecond;
constexpr int64_t kManyChanges = 300 * kSecond;
constexpr int64_t kStayMs = 600000;        // with Discord, after three changes within those five minutes
constexpr int64_t kMostFrozenMs = 3000;    // of ten seconds
constexpr int kWellKbit = 5000;            // enough to begin with, before the line is known

// The sharer's side.
struct Size {
    int w, h, fps, least, most;  // least: bits a second below which the next smaller one looks better
};
constexpr Size kSizes[] = {{2560, 1440, 60, 8000000, kMostDirect}, {1920, 1080, 60, 4500000, 30000000}, {1920, 1080, 30, 0, 18000000}};
constexpr int kSizeCount = int(std::size(kSizes));
constexpr int kToldAtOnce = 490;       // arrivals that fit in one packet, were each to need the long form
constexpr int kLeastBps = 2000000;     // below, Discord's stream is no worse
// Through Overlan's server, which somebody pays for: for each, and together.
constexpr int kRelayedMost = 8000000, kRelayedTogether = 20000000;
std::atomic<int> g_most{0};
std::atomic<bool> g_relay_freely{false};
std::atomic<int> g_sound{320000};

// Who the user said somebody is, shared by all stream calls in this helper:
// (Overlan member, Discord user id) -> what is known about it.
struct Who {
    bool known = false, ok = false, asked = false;
};
std::mutex g_who_m;
std::map<std::pair<uint32_t, std::string>, Who> g_who;

Who who_of(uint32_t member, const std::string& user)
{
    std::lock_guard lock(g_who_m);
    auto it = g_who.find({member, user});
    return it == g_who.end() ? Who{} : it->second;
}

// True when this pair was not asked before in this helper; marks it asked.
bool take_ask(uint32_t member, const std::string& user)
{
    std::lock_guard lock(g_who_m);
    auto& w = g_who[{member, user}];
    if (w.known || w.asked) return false;
    w.asked = true;
    return true;
}

// The key of hellos and handshakes: BLAKE2b of which call it is, keyed with the DAVE epoch
// authenticator. Only members of the stream call's MLS group hold that authenticator, and it changes
// whenever somebody joins or leaves. So a member of the network who is not in the call can neither
// read a hello nor make one, and Discord's servers, which never see the authenticator, cannot
// either. It does not protect against somebody who is in the call and claims to be another who is:
// that is what the question "says to be NAME, is that right?" is for.
void hello_key(const std::array<uint8_t, 32>& auth, const std::string& scope, uint8_t out[32])
{
    std::string label = "krew-direct/hello/v1|" + scope;
    crypto_generichash(out, 32, reinterpret_cast<const uint8_t*>(label.data()), label.size(), auth.data(), auth.size());
}

// The keys of one viewer's line: from a fresh X25519 exchange, so that nobody else can read it, not
// even others in the call, and nobody later who learns the call's key. False for a worthless half.
bool line_keys(const std::array<uint8_t, 32>& secret, const std::array<uint8_t, 32>& theirs, const std::array<uint8_t, 32>& viewer,
               const std::array<uint8_t, 32>& sharer, uint8_t out[64])
{
    uint8_t shared[32];
    if (crypto_scalarmult(shared, secret.data(), theirs.data()) != 0) return false;
    crypto_generichash_state s;
    crypto_generichash_init(&s, shared, sizeof shared, 64);
    static const char label[] = "krew-direct/line/v1";
    crypto_generichash_update(&s, reinterpret_cast<const uint8_t*>(label), sizeof label);
    crypto_generichash_update(&s, viewer.data(), viewer.size());
    crypto_generichash_update(&s, sharer.data(), sharer.size());
    crypto_generichash_final(&s, out, 64);
    sodium_memzero(shared, sizeof shared);
    return true;
}

uint8_t our_codecs()
{
    static const uint8_t c = uint8_t((can_decode(Codec::H264) ? 1 : 0) | (can_decode(Codec::H265) ? 2 : 0) | (can_decode(Codec::AV1) ? 4 : 0));
    return c;
}

// Greetings are: "KD", type, version, nonce (24), the sealed body and its tag (16). Each kind has one
// size, so that its length says nothing. `from` and `to` are Overlan member numbers: without them, a
// member who is not in the call could send on a hello they were sent, and be taken for its maker.
constexpr size_t kGreetingHead = 4 + 24, kGreetingTag = 16;
// codecs, flags (1: shares), from, to, length of the user id, the user id filled up
constexpr size_t kUserRoom = 20;
constexpr size_t kHelloBody = 1 + 1 + 4 + 4 + 1 + kUserRoom;
// from, to, the line's number, the public half
constexpr size_t kHandshakeBody = 4 + 4 + 4 + 32;

// Adds filler to a picture up to the encoder's rate, so that a test with small pictures fills a line.
void fill(Bytes& b, int bps, int fps, bool key)
{
    static const bool on = testing() && getenv("KREW_AV_TEST_DIRECT_FILL");
    size_t size = size_t(bps / 8 / fps * (key ? 4 : 1));
    if (!on || b.size() + 8 >= size) return;
    static const uint8_t head[] = {0, 0, 0, 1, 12};
    b.insert(b.end(), head, head + sizeof head);
    b.resize(size - 1, 0xFF);
    b.push_back(0x80);
}

SocketId open_port(const std::string& address)
{
#ifdef _WIN32
    // Windows gives them in turn, so one of ours comes within 1024. Where somebody has set another range
    // it takes a few rounds; the caller comes back. The made-up network of the tests holds all of ours on
    // other addresses, where Windows gives none of them; but 127.x is never asked about.
    for (int i = 0; i < 2048 && !address.starts_with("127."); ++i) {
        SocketId s = open_udp_bound(address, 0, 1 << 20);
        if (s == kNoSocket || is_our_port(port_of(s))) return s;
        close_socket(s);
    }
    if (!address.starts_with("127.")) return kNoSocket;
#endif
    for (int i = 0; i < kPorts; ++i)
        if (SocketId s = open_udp_bound(address, port_at(i), 1 << 20); s != kNoSocket) return s;
    return kNoSocket;
}

// One UDP socket for the whole helper, bound to our own Overlan address, and the thread that sends
// and listens. Only alive while some stream call is.
class Engine {
  public:
    static Engine& get()
    {
        static Engine e;
        return e;
    }
    void add(const std::shared_ptr<Direct>& d)
    {
        std::lock_guard lock(m_);
        all_.push_back(d);
        if (!thread_.joinable()) {
            stop_ = false;
            thread_ = std::thread([this] { loop(); });
        }
        cv_.notify_all();
        wake_.ring();
    }
    void wake() { wake_.ring(); }
    void stop()
    {
        std::thread t;
        {
            std::lock_guard lock(m_);
            stop_ = true;
            t = std::move(thread_);
            for (auto& d : all_) d->stop();
        }
        cv_.notify_all();
        wake_.ring();
        if (t.joinable()) t.join();
    }

  private:
    void close()
    {
        if (sock_ != kNoSocket) close_socket(sock_);
        sock_ = kNoSocket;
        bound_.clear();
    }
    void bind(const overlan::Snapshot& snap)
    {
        if (!snap.usable()) return close();
        if (sock_ != kNoSocket && bound_ == snap.self_address) return;
        int64_t now = now_ms();
        if (now < bind_at_) return;
        close();
        sock_ = open_port(snap.self_address);
        if (sock_ != kNoSocket) bound_ = snap.self_address;
        bind_at_ = now + 2000;
        say("direct: our Overlan address %s", sock_ != kNoSocket ? "is listened on" : "cannot be listened on");
    }
    void loop()
    {
        name_thread("av-direct");
        quick_thread();
        auto send = [this](const std::string& ip, int port, const void* data, size_t size) {
            return sock_ != kNoSocket && send_to(sock_, ip, port, data, size);
        };
        overlan::Snapshot snap;
        uint64_t generation = 0;
        for (;;) {
            std::vector<std::shared_ptr<Direct>> all;
            {
                std::lock_guard lock(m_);
                if (stop_ && all_.empty()) break;
                all = all_;
            }
            if (all.empty()) {
                // Out of the call: Overlan is not asked either.
                close();
                overlan::watch().stop();
                std::unique_lock lock(m_);
                cv_.wait(lock, [&] { return stop_ || !all_.empty(); });
                continue;
            }
            overlan::watch().start();
            overlan::watch().renew(snap, generation);
            bind(snap);
            for (int i = 0; sock_ != kNoSocket && i < 256; ++i) {
                uint8_t b[2048];
                std::string ip;
                int port = 0;
                long n = recv_from(sock_, b, sizeof b, ip, port);
                if (n < 0) break;
                if (n < 32 || !is_our_port(port) || b[0] != 'K' || b[1] != 'D' || b[3] != kVersion) continue;
                for (auto& d : all) d->packet(b, size_t(n), ip, port, snap, now_us(), send);
            }
            int64_t wait = 50000;
            for (auto& d : all) {
                int64_t w = d->tick(now_us(), snap, send);
                if (w >= 0) wait = std::min(wait, w);
                else {
                    std::lock_guard lock(m_);
                    std::erase(all_, d);
                }
            }
            all.clear();
            // Between packets that are due the poll's milliseconds are too coarse.
            if (wait < 2000) sleep_us(std::clamp<int64_t>(wait, 200, 1000));
            Poll p[2] = {{sock_, kPollIn, 0}, {wake_.fd(), kPollIn, 0}};
            if (poll_sockets(p, 2, wait < 2000 ? 0 : int(wait / 1000)) > 0 && p[1].revents) wake_.clear();
        }
        close();
        overlan::watch().stop();
    }

    std::mutex m_;
    std::condition_variable cv_;
    std::vector<std::shared_ptr<Direct>> all_;
    std::thread thread_;
    Wake wake_;
    bool stop_ = false;
    SocketId sock_ = kNoSocket;
    std::string bound_;
    int64_t bind_at_ = 0;
};

} // namespace

Direct::Direct(std::string call, bool own, std::string user, Sink sink)
  : call_(std::move(call)), own_(own), user_(std::move(user)), sink_(std::move(sink))
{
}

Direct::~Direct() = default;

void Direct::start()
{
    if (own_) card_codecs_look();
    Engine::get().add(shared_from_this());
}

void Direct::stop()
{
    {
        std::lock_guard lock(m_);
        closing_ = true;
    }
    Engine::get().wake();
}

void Direct::set(View v)
{
    std::lock_guard lock(m_);
    if (!v.keys.empty() && (keys_.empty() || keys_.front().auth != v.keys.front())) {
        // Not everybody hears of a new epoch in the same moment. Yet who has left must not be able
        // to go on with the old one, so it holds for a few seconds only.
        if (keys_.size() > 1) keys_.pop_back();
        if (!keys_.empty()) keys_.front().until = now_ms() + kOldKeyMs;
        keys_.insert(keys_.begin(), {v.keys.front(), 0});
        next_hello_ = 0;
        greeted_.clear();
    }
    if (v.feed != view_.feed) next_hello_ = 0;
    view_ = std::move(v);
}

void Direct::let_go(const std::string& user, bool fault)
{
    std::lock_guard lock(m_);
    auto it = watching_.find(user);
    if (it == watching_.end() || it->second.step != Step::On) return;
    it->second.over = true;
    it->second.fault = fault;
    it->second.why = fault ? "silent" : "ended";
}

void Direct::need_key(const std::string& user)
{
    std::lock_guard lock(m_);
    if (auto it = watching_.find(user); it != watching_.end() && it->second.in) it->second.in->need_key();
}

void Direct::voice_late()
{
    std::lock_guard lock(m_);
    for (auto& [member, v] : viewers_) v->out.voice_late(now_us());
}

void Direct::sound(const uint8_t* opus, size_t size, int64_t at)
{
    {
        std::lock_guard lock(sounds_m_);
        if (sounds_.size() < 50) sounds_.emplace_back(at, Bytes(opus, opus + size));
    }
    Engine::get().wake();
}

// ---- greetings

Bytes Direct::greet(uint8_t type, const uint8_t* body, size_t size) const
{
    if (!view_.up || keys_.empty()) return {};
    uint8_t key[32];
    hello_key(keys_.front().auth, view_.scope, key);
    Bytes out(kGreetingHead + size + kGreetingTag);
    out[0] = 'K';
    out[1] = 'D';
    out[2] = type;
    out[3] = kVersion;
    randombytes_buf(&out[4], 24);
    crypto_aead_xchacha20poly1305_ietf_encrypt(&out[kGreetingHead], nullptr, body, size, out.data(), 4, nullptr, &out[4], key);
    sodium_memzero(key, sizeof key);
    return out;
}

bool Direct::ungreet(const uint8_t* p, size_t n, uint8_t* body, size_t size) const
{
    if (!view_.up || n != kGreetingHead + size + kGreetingTag) return false;
    int64_t now = now_ms();
    for (auto& k : keys_) {
        if (k.until && now > k.until) continue;
        uint8_t key[32];
        hello_key(k.auth, view_.scope, key);
        bool good = crypto_aead_xchacha20poly1305_ietf_decrypt(body, nullptr, nullptr, p + kGreetingHead, n - kGreetingHead, p, 4, p + 4, key) == 0;
        sodium_memzero(key, sizeof key);
        if (good) return true;
    }
    return false;
}

Bytes Direct::hello(uint32_t from, uint32_t to) const
{
    if (user_.empty() || user_.size() > kUserRoom) return {};
    uint8_t b[kHelloBody] = {};
    b[0] = our_codecs();
    b[1] = own_ && view_.feed ? 1 : 0;
    put32(b + 2, from);
    put32(b + 6, to);
    b[10] = uint8_t(user_.size());
    memcpy(b + 11, user_.data(), user_.size());
    return greet(kHello, b, sizeof b);
}

Bytes Direct::handshake(uint8_t type, uint32_t from, uint32_t to, uint32_t tag, const std::array<uint8_t, 32>& half) const
{
    uint8_t b[kHandshakeBody];
    put32(b, from);
    put32(b + 4, to);
    put32(b + 8, tag);
    memcpy(b + 12, half.data(), 32);
    return greet(type, b, sizeof b);
}

void Direct::packet(const uint8_t* p, size_t n, const std::string& ip, int port, const overlan::Snapshot& snap, int64_t now, const Send& send)
{
    std::lock_guard lock(m_);
    if (closing_) return;
    now_ = now;
    if (p[2] == kSealedType) {
        Bytes plain;
        uint64_t number;
        uint32_t tag = be32(p + 4);
        for (auto& [member, v] : viewers_)
            if (v->session->tag() == tag && v->address == ip && v->session->open(p, n, plain, number)) return from_viewer(*v, plain, send);
        for (auto& [user, w] : watching_)
            if (w.session && w.tag == tag && w.address == ip && w.session->open(p, n, plain, number)) return from_sharer(user, w, plain, number);
        return;
    }
    const overlan::Member* from = snap.at(ip);
    if (!from || from->node_id == snap.self_id || !from->online) return;
    if (p[2] == kHello) on_hello(p, n, *from, port, snap, send);
    else if (p[2] == kJoin) on_join(p, n, *from, port, snap, send);
    else if (p[2] == kAccept) on_accept(p, n, *from, snap);
}

void Direct::on_hello(const uint8_t* p, size_t n, const overlan::Member& from, int port, const overlan::Snapshot& snap, const Send& send)
{
    uint8_t b[kHelloBody];
    if (!ungreet(p, n, b, sizeof b) || be32(b + 2) != from.node_id || be32(b + 6) != snap.self_id || b[10] > kUserRoom) return;
    std::string user(reinterpret_cast<const char*>(b + 11), b[10]);
    // Discord's own list of who is in the call has the last word on who can be in it.
    if (user == user_ || !view_.users.contains(user)) return;
    auto& peer = peers_[from.node_id];
    bool fresh = peer.user != user;
    if (fresh) {
        peer = Peer{};
        peer.member = from.node_id;
        peer.user = user;
        say("direct: %s hears member %u", call_.c_str(), unsigned(from.node_id));
    }
    peer.name = from.name;
    peer.address = from.address;
    // Another one than before when their Krew was started again: they do not know ours yet.
    fresh |= peer.port != port;
    peer.port = port;
    peer.codecs = b[0];
    bool sharing = b[1] & 1;
    if (sharing && !peer.sharing)
        if (auto w = watching_.find(user); w != watching_.end() && !w->second.fallen) w->second.rest_until = 0;
    peer.sharing = sharing;
    peer.heard_at = now_;
    if (!fresh) return;
    // Heard for the first time: answer at once, so that they need not wait for our next hello.
    Bytes answer = hello(snap.self_id, from.node_id);
    if (!answer.empty()) send(from.address, port, answer.data(), answer.size());
}

// Somebody wants to watch directly. They are in the call, or they could not have sealed this.
void Direct::on_join(const uint8_t* p, size_t n, const overlan::Member& from, int port, const overlan::Snapshot& snap, const Send& send)
{
    uint8_t b[kHandshakeBody];
    if (!own_ || !view_.feed || !ungreet(p, n, b, sizeof b) || be32(b) != from.node_id || be32(b + 4) != snap.self_id) return;
    auto peer = peers_.find(from.node_id);
    if (peer == peers_.end() || peer->second.refused || !(peer->second.codecs & 1)) return;
    uint32_t tag = be32(b + 8);
    std::array<uint8_t, 32> theirs;
    memcpy(theirs.data(), b + 12, 32);
    auto& v = viewers_[from.node_id];
    if (!v || v->session->tag() != tag || v->theirs != theirs) {
        std::array<uint8_t, 32> secret, ours;
        randombytes_buf(secret.data(), secret.size());
        crypto_scalarmult_base(ours.data(), secret.data());
        uint8_t keys[64];
        bool good = line_keys(secret, theirs, theirs, ours, keys);
        sodium_memzero(secret.data(), secret.size());
        if (!good) {
            if (!v) viewers_.erase(from.node_id);
            return;
        }
        v = std::make_unique<Viewer>(from.path == "relay" && !g_relay_freely ? kRelayedMost : kSizes[0].most);
        v->member = from.node_id;
        v->address = from.address;
        v->port = port;
        v->user = peer->second.user;
        v->codecs = peer->second.codecs;
        v->theirs = theirs;
        v->ours = ours;
        v->session = std::make_unique<Session>(tag, keys, keys + 32);
        v->heard_at = now_;
        sodium_memzero(keys, sizeof keys);
        say("direct: member %u joins", unsigned(from.node_id));
    }
    // Also when the first answer was lost and they ask once more.
    Bytes answer = handshake(kAccept, snap.self_id, from.node_id, tag, v->ours);
    if (!answer.empty()) send(from.address, port, answer.data(), answer.size());
}

void Direct::on_accept(const uint8_t* p, size_t n, const overlan::Member& from, const overlan::Snapshot& snap)
{
    uint8_t b[kHandshakeBody];
    if (!ungreet(p, n, b, sizeof b) || be32(b) != from.node_id || be32(b + 4) != snap.self_id) return;
    uint32_t tag = be32(b + 8);
    for (auto& [user, w] : watching_) {
        if (w.step != Step::Joining || w.tag != tag || w.member != from.node_id) continue;
        std::array<uint8_t, 32> theirs;
        memcpy(theirs.data(), b + 12, 32);
        uint8_t keys[64];
        if (!line_keys(w.secret, theirs, w.ours, theirs, keys)) return;
        w.session = std::make_unique<Session>(tag, keys + 32, keys);
        sodium_memzero(keys, sizeof keys);
        sodium_memzero(w.secret.data(), w.secret.size());
        w.step = Step::Trying;
        w.since = w.heard_at = w.calm_at = now_;
        return;
    }
}

// ---- the one who shares

size_t Direct::say_to(Viewer& v, const Bytes& plain, const Send& send)
{
    uint16_t number;
    Bytes b = v.session->seal(plain, number);
    int64_t now = now_us();
    send(v.address, v.port, b.data(), b.size());
    v.out.sent(number, b.size(), now);
    return b.size();
}

void Direct::from_viewer(Viewer& v, const Bytes& b, const Send& send)
{
    v.heard_at = now_;
    const uint8_t* p = b.data() + 1;
    size_t n = b.size() - 1;
    switch (b[0]) {
    case kArrivals: v.out.arrivals(p, n, now_); break;
    case kAgain: v.out.again(p, n, now_); break;
    case kSoundAgain: v.out.sound_again(p, n); break;
    case kKey: {
        v.out.key_wanted(n && p[0], now_);
        // Who asks on and on can make nothing of it, whatever their decoder promised.
        auto& s = stages_[v.stage];
        if (now_ - s.refused_at > 20 * kSecond) {
            s.refused_at = now_;
            s.refused = 0;
        }
        if (s.share && s.codec != Codec::H264 && ++s.refused > 12) s.share->codec_refused();
        break;
    }
    case kPing: {
        // t, round trip, loss in ten thousandths, whether pictures are wanted
        if (n < 9) break;
        v.out.line(be16(p + 4), be16(p + 6) / 1e4, now_);
        if (p[8] && !v.wants) v.wants_at = now_;
        v.wants = p[8];
        Bytes pong(b.begin(), b.begin() + 5);
        pong[0] = kPong;
        pong.resize(16);
        pong[14] = view_.sound;
        int w = 0, h = 0;
        if (view_.feed) view_.feed->size(w, h);
        auto& s = kSizes[stages_[v.stage].size];
        if (w > 0) fit(w, h, s.w, s.h, w, h);
        put16(&pong[5], uint16_t(w));
        put16(&pong[7], uint16_t(h));
        pong[9] = uint8_t(s.fps);
        put32(&pong[10], uint32_t(v.out.encoder_bps() / 1000));
        pong[15] = v.out.full();
        say_to(v, pong, send);
        break;
    }
    case kBye: v.heard_at = 0; break;
    default: break;
    }
}

// On the encoder's thread.
void Direct::encoded(Stage& s, const uint8_t* data, size_t size, bool key, int64_t at)
{
    auto p = std::make_shared<Picture>();
    p->data.assign(data, data + size);
    p->at_us = at;
    p->key = key;
    p->codec = s.codec;
    if (p->codec == Codec::H264) fill(p->data, s.rate.load(), kSizes[s.size].fps, key);
    {
        std::lock_guard lock(s.m);
        if (s.fresh.size() < 120) s.fresh.push_back(std::move(p));
    }
    Engine::get().wake();
}

// Smaller when the line has too little for this size for three seconds, larger again after eight good
// ones: a change is a key picture, and going up and down is seen more than a size is.
void Direct::size_up(Stage& s, int bps, bool full)
{
    // The better codecs need less for the same picture.
    if (s.asked != Codec::H264) bps = int(std::min<int64_t>(int64_t(bps) * 25 / 16, INT32_MAX));
    int w = 0, h = 0;
    view_.feed->size(w, h);
    int first = h > 0 && h <= 1080 && w <= 1920 ? 1 : 0;
    int want = std::max(s.size.load(), first);
    if (!s.share && &s != stages_)
        while (want + 1 < kSizeCount && bps < kSizes[want].least * 0.8) ++want;  // the thin ones begin with what fits
    if (s.share && now_ - s.since > 6 * kSecond) {
        bool low = full && want + 1 < kSizeCount && bps < kSizes[want].least * 0.8;
        bool high = want > first && (!full || bps > kSizes[want - 1].least * 1.2);
        if (!low) s.low_at = 0;
        else if (!s.low_at) s.low_at = now_;
        if (!high) s.high_at = 0;
        else if (!s.high_at) s.high_at = now_;
        if (s.low_at && now_ - s.low_at > 3 * kSecond) ++want;
        else if (s.high_at && now_ - s.high_at > 8 * kSecond) --want;
    }
    if (want == s.size && s.share) return;
    s.size = want;
    s.low_at = s.high_at = 0;
    Share::Plan plan;
    plan.what = "screen";
    plan.w = kSizes[want].w;
    plan.h = kSizes[want].h;
    plan.fps = kSizes[want].fps;
    plan.most = kSizes[want].most;
    plan.from = view_.feed;
    // The better codecs of a graphics card say the same with two thirds of the bits.
    if (s.asked != Codec::H264) plan.most = plan.most * 16 / 25;
    if (s.share) return s.share->change(plan);
    s.since = now_;
    s.feed = view_.feed;
    for (auto& [member, v] : viewers_)
        if (&stages_[v->stage] == &s) v->out.new_source();
    s.codec = Codec::H264;
    s.waits = 0;
    s.share = std::make_unique<Share>(
        plan, [this, &s](const uint8_t* p, size_t n, bool key, int64_t at) { encoded(s, p, n, key, at); }, [] {}, [](std::string) {}, [](std::string) {},
        // A picture left out is better than one that waits: the line takes what it takes.
        [&s] { return s.waits < 200; }, [&s](Codec c) { s.codec = c; });
    s.share->set_codec(s.asked);
}

// Who is still there, what each may have, who shares an encoder with whom, and who is better off
// with Discord's stream.
void Direct::sort_viewers(const overlan::Snapshot& snap, const Send& send)
{
    int wanting = 0, relayed = 0;
    for (auto& [member, v] : viewers_) {
        auto* m = snap.by_id(member);
        wanting += v->wants;
        relayed += v->wants && m && m->path == "relay";
    }
    auto bye = [&](Viewer& v, uint8_t why) {
        for (int i = 0; i < 2; ++i) say_to(v, {kBye, why}, send);
    };
    std::erase_if(viewers_, [&](auto& x) {
        auto& v = *x.second;
        auto* m = snap.by_id(v.member);
        bool gone = now_ - v.heard_at > 3 * kSecond || !m || !m->online || m->address != v.address || !view_.users.contains(v.user);
        if (gone || !view_.feed) {
            if (!gone) bye(v, 1);
            say("direct: member %u is no longer served", unsigned(v.member));
            return true;
        }
        int most = kSizes[0].most;
        if (m->path == "relay" && !g_relay_freely) most = std::min(kRelayedMost, kRelayedTogether / std::max(1, relayed));
        if (int all = g_most) most = std::min(most, all / std::max(1, wanting));
        v.out.set_ceiling(most);
        return false;
    });
    // Whose line has been full for a second and a half while that of another has room to spare goes to the second encoder, so that
    // the others need not wait for them. When it has room there for a while they come back, and stay away longer each time
    // that was too early.
    int best = 0;
    for (auto& [member, v] : viewers_)
        if (v->wants && !v->stage && !v->out.full() && now_ - v->wants_at > 6 * kSecond) best = std::max(best, v->out.encoder_bps());
    Viewer* worst = nullptr;
    for (auto& [member, x] : viewers_) {
        auto& v = *x;
        if (!v.wants || now_ - v.wants_at < 8 * kSecond) continue;
        int bps = v.out.encoder_bps();
        bool full = v.out.full(), other = v.stage ? !full : full && bps * 1.2 < best;
        if (!other) v.other_at = 0;
        else if (!v.other_at) v.other_at = now_;
        if (v.other_at && now_ - v.other_at > (v.stage ? v.back_after : 3 * kSecond / 2)) {
            v.stage = !v.stage;
            if (!v.stage) v.back_after = std::min(v.back_after * 2, 300 * kSecond);
            v.other_at = 0;
            v.out.new_source();
        }
        if (!full || bps >= kLeastBps) v.thin_at = 0;
        else if (!v.thin_at) v.thin_at = now_;
        if (v.thin_at && now_ - v.thin_at > 5 * kSecond && (!worst || bps < worst->out.encoder_bps())) worst = &v;
    }
    // One at a time, the worst line first: what they had goes to the others, which may be enough.
    if (worst && now_ - refused_at_ > 5 * kSecond) {
        refused_at_ = now_;
        bye(*worst, 2);
        say("direct: the line to member %u is too thin", unsigned(worst->member));
        viewers_.erase(worst->member);
    }
}

int64_t Direct::play(int which, const Send& send)
{
    auto& s = stages_[which];
    if (s.share && s.feed != view_.feed) s.share.reset();  // that screen is no longer shared
    int bps = 0;
    bool full = false;
    for (auto& [member, v] : viewers_) {
        if (!v->wants || v->stage != which) continue;
        int b = v->out.encoder_bps();
        bps = bps ? std::min(bps, b) : b;
        full |= v->out.full();
    }
    if (!bps) {
        // Nobody watches: the encoder goes, a few seconds later in case somebody comes back.
        if (!s.share) return 50000;
        if (!s.idle_at) s.idle_at = now_;
        if (view_.feed && now_ - s.idle_at < 3 * kSecond) return 50000;
        s.share.reset();
        s.idle_at = 0;
        std::lock_guard lock(s.m);
        s.fresh.clear();
        return 50000;
    }
    s.idle_at = 0;
    // The best that the card encodes and everybody here decodes.
    uint8_t all = 7;
    for (auto& [member, v] : viewers_)
        if (v->wants && v->stage == which) all &= v->codecs;
    Codec best = Codec::H264;
    for (Codec c : card_codecs())
        if (all & (c == Codec::AV1 ? 4 : c == Codec::H265 ? 2 : 0)) {
            best = c;
            break;
        }
    if (best != s.asked) {
        s.asked = best;
        if (s.share) s.share->set_codec(best);
    }
    size_up(s, bps, full);
    s.rate = std::min(bps, s.asked == Codec::H264 ? kSizes[s.size].most : kSizes[s.size].most * 16 / 25);
    s.share->set_rate(s.rate);
    std::deque<std::shared_ptr<const Picture>> fresh;
    {
        std::lock_guard lock(s.m);
        fresh.swap(s.fresh);
    }
    int64_t wait = 5000;
    int waits = 0;
    for (auto& [member, v] : viewers_) {
        if (!v->wants || v->stage != which) continue;
        for (auto& p : fresh) v->out.picture(p, now_);
        if (v->out.take_wants_key()) s.share->need_key();
        Bytes plain;
        for (int i = 0; i < 64 && v->out.take(plain, now_us()); ++i) say_to(*v, plain, send);
        wait = std::min(wait, v->out.wait_us());
        waits = std::max(waits, v->out.queue_ms());
    }
    s.waits = waits;
    if (now_ - s.noted_at > 10 * kSecond) {
        s.noted_at = now_;
        int to = 0;
        for (auto& [member, v] : viewers_) to += v->wants && v->stage == which;
        note("straight to %d: %d kbit each, the line is %s, %d ms wait in it", to, bps / 1000, full ? "full" : "not full", waits);
    }
    return wait;
}

int64_t Direct::serve(const overlan::Snapshot& snap, const Send& send)
{
    sort_viewers(snap, send);
    std::deque<std::pair<int64_t, Bytes>> sounds;
    {
        std::lock_guard lock(sounds_m_);
        sounds.swap(sounds_);
    }
    bool heard = false;
    for (auto& [member, v] : viewers_) {
        if (!v->wants) continue;
        heard = true;
        for (auto& [at, opus] : sounds) v->out.sound(opus, at, now_);
    }
    sound_bps_ = heard && view_.sound ? g_sound.load() : 0;
    int64_t first = play(0, send);
    return std::min(first, play(1, send));
}

// ---- the one who watches

void Direct::say_to(Watching& w, const Bytes& plain, const Send& send)
{
    uint16_t number;
    Bytes b = w.session->seal(plain, number);
    send(w.address, w.port, b.data(), b.size());
}

void Direct::go(const std::string& user, Watching& w, Way way)
{
    if (w.way == way) return;
    w.way = way;
    told_at_ = 0;
    if (sink_.way) sink_.way(user, way);
}

void Direct::fall(const std::string& user, Watching& w, const char* why, bool fault, int64_t rest_ms, const Send& send)
{
    if (w.session)
        for (int i = 0; i < 2; ++i) say_to(w, {kBye, 0}, send);
    if (fault && w.step == Step::On) {
        w.fallen = true;
        w.changes.push_back(now_);
        while (now_ - w.changes.front() > kManyChanges) w.changes.pop_front();
        if (w.changes.size() >= 3) {
            rest_ms = kStayMs;
            w.changes.clear();
        }
    }
    say("direct: back to Discord's stream: %s", why);
    w.why = why;
    w.session.reset();
    w.in.reset();
    w.step = Step::Resting;
    w.rest_until = now_ + rest_ms * 1000;
    w.wants = w.ready = w.over = false;
    if (std::exchange(w.loud, false) && sink_.loud) sink_.loud(user, false);
    go(user, w, Way::Discord);
}

void Direct::from_sharer(const std::string& user, Watching& w, const Bytes& b, uint64_t number)
{
    if (now_ - w.heard_at > kSecond) w.calm_at = now_;
    w.heard_at = now_;
    w.gauge.packet(number);
    w.arrivals.packet(uint16_t(number), now_);
    if (b[0] == kPicture && w.in) w.in->piece(b.data(), b.size(), now_);
    else if (b[0] == kSound && w.in) w.in->sound(b.data(), b.size(), now_);
    else if (b[0] == kPong && b.size() >= 16) {
        if (bool loud = b[14] && w.step == Step::On; loud != w.loud) {
            w.loud = loud;
            if (sink_.loud) sink_.loud(user, loud);
        }
        int rtt = int(uint32_t(now_ / 1000) - be32(&b[1]));
        if (rtt >= 0 && rtt < 5000) w.rtt += (rtt - w.rtt) / 4;
        w.w = be16(&b[5]);
        w.h = be16(&b[7]);
        w.fps = b[9];
        w.full = b[15];
        w.kbit = int(std::min<uint32_t>(be32(&b[10]), 1000000));
    }
    else if (b[0] == kBye) {
        w.over = true;
        w.fault = b.size() > 1 && b[1] == 2;
        w.why = w.fault ? "thin" : "ended";
    }
}

int64_t Direct::watch(const std::string& user, Watching& w, const overlan::Snapshot& snap, const Send& send)
{
    const Peer* peer = nullptr;
    for (auto& [member, p] : peers_)
        if (p.user == user && p.ok && p.sharing) peer = &p;
    bool here = view_.looks.contains(user) && peer && snap.usable();
    if (w.step == Step::Resting) {
        if (!here || !view_.up || now_ < w.rest_until) return 50000;
        w.member = peer->member;
        w.address = peer->address;
        w.port = peer->port;
        randombytes_buf(w.secret.data(), w.secret.size());
        crypto_scalarmult_base(w.ours.data(), w.secret.data());
        w.tag = randombytes_random();
        w.step = Step::Joining;
        w.since = now_;
        w.joined_at = 0;
        w.why.clear();
        w.rtt = 80;
        w.gauge = {};
        w.arrivals = {};
    }
    if (!here) {
        // Looked away or nothing shared any more, which is no fault of the way; or the network is gone.
        bool away = !view_.looks.contains(user);
        bool ended = std::any_of(peers_.begin(), peers_.end(), [&](auto& p) { return p.second.user == user && !p.second.sharing; });
        fall(user, w, away ? "nobody looks" : ended ? "ended" : "Overlan does not reach them", !away && !ended, 0, send);
        return 50000;
    }
    if (w.step == Step::Joining) {
        if (now_ - w.since > 4 * kSecond) {
            fall(user, w, "no answer", false, 15000, send);
            return 50000;
        }
        if (now_ - w.joined_at > 400000) {
            w.joined_at = now_;
            Bytes b = handshake(kJoin, snap.self_id, w.member, w.tag, w.ours);
            if (!b.empty()) send(w.address, w.port, b.data(), b.size());
        }
        return 20000;
    }

    int64_t silent = now_ - w.heard_at;
    if (w.over) {
        fall(user, w, std::string(w.why).c_str(), w.fault, w.why == "thin" ? 60000 : 0, send);
        return 50000;
    }
    if (silent > kSilent) {
        fall(user, w, "silent", true, 0, send);
        return 50000;
    }
    if (w.step == Step::On) go(user, w, silent > kQuiet ? Way::Both : Way::Direct);

    // After a fall the way has to be good for a while before pictures are sent over it again.
    if (!w.wants && (!w.fallen || now_ - w.calm_at > kGoodAgain)) {
        w.wants = true;
        w.wants_at = now_;
        w.ping_at = 0;
        w.freezes = 0;
        w.frozen.clear();
        w.in = std::make_unique<Inlet>();
    }
    if (now_ >= w.ping_at) {
        w.ping_at = now_ + 200000;
        w.loss = w.gauge.tick();
        if (w.in) w.in->line(w.rtt, w.loss);
        Bytes b(10);
        b[0] = kPing;
        put32(&b[1], uint32_t(now_ / 1000));
        put16(&b[5], uint16_t(w.rtt));
        put16(&b[7], uint16_t(w.loss * 10000));
        b[9] = w.wants;
        say_to(w, b, send);
    }
    if (!w.in) return 20000;
    if (now_ >= w.arrivals_at && w.arrivals.any()) {
        w.arrivals_at = now_ + 50000;
        // A computer that was busy for a moment has more to tell than fits in one packet, and just then it matters.
        while (w.arrivals.any()) {
            Bytes b = w.arrivals.report(1, 2, kToldAtOnce);
            b.insert(b.begin(), kArrivals);
            say_to(w, b, send);
        }
    }
    if (now_ >= w.ask_at) {
        w.ask_at = now_ + 5000;
        auto gone = w.in->missing(now_);
        for (size_t at = 0; at < gone.size(); at += 180) {
            Bytes b{kAgain};
            for (size_t i = at; i < std::min(gone.size(), at + 180); ++i) {
                b.resize(b.size() + 6);
                put32(&b[b.size() - 6], gone[i].first);
                put16(&b[b.size() - 2], gone[i].second);
            }
            say_to(w, b, send);
        }
        if (auto quiet = w.in->missing_sounds(now_); !quiet.empty()) {
            Bytes b(1 + 2 * quiet.size());
            b[0] = kSoundAgain;
            for (size_t i = 0; i < quiet.size(); ++i) put16(&b[1 + 2 * i], quiet[i]);
            say_to(w, b, send);
        }
        if (w.in->take_wants_key(now_)) say_to(w, {kKey, uint8_t(w.in->waiting())}, send);
    }

    Inlet::Sound heard;
    while (w.in->next_sound(heard, now_))
        if (w.loud && sink_.sound) sink_.sound(user, heard.number, uint32_t(heard.at_us * 48 / 1000), std::move(heard.opus));
    auto& told = w.in->told();
    Frame f;
    Codec codec;
    while (w.in->next(f, codec, now_)) {
        if (w.step == Step::Trying && w.ready && f.key) {
            w.step = Step::On;
            w.since = now_;
            w.freezes = told.freezes;
            w.frozen = {{now_, told.frozen_ms}};
            if (w.fallen) w.changes.push_back(now_);
            say("direct: the pictures come directly now");
            go(user, w, Way::Direct);
        }
        if (w.step == Step::On && sink_.frame) sink_.frame(user, codec, std::move(f));
        f = {};
    }
    if (w.step == Step::Trying && !w.ready) {
        // Discord's pictures stay until these are as good: whole, and with some rate behind them.
        int64_t tried = now_ - w.wants_at;
        if (told.freezes != w.freezes) {
            w.freezes = told.freezes;
            w.calm_at = now_;
        }
        bool whole = told.pictures > 5 && now_ - std::max(w.calm_at, w.wants_at) > kSecond;
        if (whole && (w.kbit >= kWellKbit || (!w.full && tried > 2 * kSecond) || tried > 6 * kSecond)) {
            w.ready = true;
            say_to(w, {kKey, 0}, send);
            w.ask_at = now_ + kSecond;
        }
        else if (tried > 15 * kSecond) fall(user, w, "not good enough", false, 30000, send);
    }
    else if (w.step == Step::Trying && now_ >= w.ask_at) say_to(w, {kKey, 0}, send);
    if (w.step == Step::On) {
        if (now_ - w.frozen.back().first > kSecond) w.frozen.emplace_back(now_, told.frozen_ms);
        while (now_ - w.frozen.front().first > 11 * kSecond) w.frozen.pop_front();
        if (told.frozen_ms - w.frozen.front().second > kMostFrozenMs) fall(user, w, "it stands still too often", true, 0, send);
    }
    return 2500;
}

// ---- both

void Direct::tell(const overlan::Snapshot& snap)
{
    std::string peers, watches, viewers;
    auto more = [](std::string& all, const std::string& one) { all += (all.empty() ? "" : ",") + one; };
    for (auto& [id, p] : peers_) {
        const overlan::Member* m = snap.at(p.address);
        more(peers, Obj().i("member", p.member).s("name", p.name).s("user", p.user).b("ok", p.ok).b("sharing", p.sharing)
                        .s("path", m ? m->path : "").i("rtt", m && m->has_rtt ? m->rtt_ms : -1).i("loss", m && m->has_loss ? m->loss_pct : -1).done());
    }
    bool moving = false;
    for (auto& [user, w] : watching_) {
        if (!view_.looks.contains(user)) continue;
        bool on = w.step == Step::On;
        moving |= w.in != nullptr;
        Obj o;
        o.s("user", user).b("sound", w.loud).s("way", on ? "direct" : w.step == Step::Resting ? "discord" : "trying").s("why", w.why);
        if (w.in) {
            auto& t = w.in->told();
            o.i("w", w.w).i("h", w.h).i("fps", w.fps).i("rtt", w.rtt).i("loss", int(w.loss * 100 + 0.5)).i("held", w.in->hold_ms()).i("kbit", w.kbit)
                .i("pictures", int64_t(t.pictures)).i("freezes", t.freezes).i("frozen", t.frozen_ms);
            // On one machine both clocks are the same one.
            if (testing()) o.i("delay", t.delay_us / 1000).i("repaired", int64_t(t.repaired)).i("asked", int64_t(t.asked)).i("bytes", int64_t(t.bytes));
        }
        more(watches, o.done());
    }
    for (auto& [member, v] : viewers_) {
        moving |= v->wants;
        more(viewers, Obj().s("user", v->user).b("on", v->wants).i("rtt", v->out.rtt_ms()).i("loss", int(v->out.loss() * 100 + 0.5))
                          .i("kbit", v->out.target_bps() / 1000).i("queue", v->out.queue_ms()).i("again", int64_t(v->out.sent_again())).done());
    }
    std::string line = Obj().s("on", "direct").s("id", call_).b("overlan", snap.usable()).b("secure", view_.up).b("sharing", view_.feed != nullptr)
                           .raw("peers", "[" + peers + "]").raw("watches", "[" + watches + "]").raw("viewers", "[" + viewers + "]").done();
    // Numbers that move are told once a second.
    if (line == told_ || (moving && now_ - told_at_ < kSecond)) return;
    told_at_ = now_;
    emit(told_ = line);
}

int64_t Direct::tick(int64_t now, const overlan::Snapshot& snap, const Send& send)
{
    std::unique_lock lock(m_);
    now_ = now;
    if (closing_) {
        sink_ = {};
        for (auto& [user, w] : watching_)
            if (w.session) fall(user, w, "the call is over", false, 0, send);
        for (auto& [member, v] : viewers_)
            for (int i = 0; i < 2; ++i) say_to(*v, {kBye, 1}, send);
        viewers_.clear();
        std::unique_ptr<Share> last[2] = {std::move(stages_[0].share), std::move(stages_[1].share)};
        lock.unlock();
        return -1;
    }
    std::erase_if(peers_, [&](auto& x) {
        auto* m = snap.by_id(x.first);
        auto& p = x.second;
        return now - p.heard_at > kPeerGone || !m || !m->online || m->address != p.address || !view_.users.contains(p.user);
    });
    for (auto& [id, p] : peers_) {
        Who w = who_of(p.member, p.user);
        p.ok = w.known && w.ok;
        p.refused = w.known && !w.ok;
        if (!w.known && take_ask(p.member, p.user))
            emit(Obj().s("on", "direct_ask").s("id", call_).i("member", p.member).s("overlan", p.name).s("user", p.user).done());
    }
    if (snap.usable() && view_.up && now >= next_hello_) {
        next_hello_ = now + kHelloEvery;
        for (auto& m : snap.members) {
            if (!m.online || m.address == snap.self_address || m.node_id == snap.self_id) continue;
            auto peer = peers_.find(m.node_id);
            bool known = peer != peers_.end();
            if (int& turns = greeted_[m.node_id]; known) turns = 0;
            else if (turns++ >= kEager && turns % kEager) continue;
            Bytes b = hello(snap.self_id, m.node_id);
            if (b.empty()) continue;
            if (known) send(m.address, peer->second.port, b.data(), b.size());
            else for (int i = 0; i < kPorts; ++i) send(m.address, port_at(i), b.data(), b.size());
        }
    }
    int64_t wait = own_ ? serve(snap, send) : 50000;
    if (!own_) {
        for (auto& user : view_.looks) watching_[user];
        for (auto& [user, w] : watching_) wait = std::min(wait, watch(user, w, snap, send));
    }
    tell(snap);
    return wait;
}

void seed_known(const Json& list)
{
    if (list.kind != Json::List) return;
    std::lock_guard lock(g_who_m);
    for (auto& e : list.list) {
        if (e.kind != Json::Object) continue;
        uint32_t member = uint32_t(std::clamp<double>(e.num("member", 0), 0, 4294967295.0));
        std::string user = e.str("user");
        if (!member || user.empty()) continue;
        g_who[{member, user}] = {true, e.flag("ok"), true};
    }
}

void confirm(uint32_t member, const std::string& user, bool ok)
{
    {
        std::lock_guard lock(g_who_m);
        g_who[{member, user}] = {true, ok, true};
    }
    Engine::get().wake();
}

void limits(int most, bool relay, int sound)
{
    g_sound = sound;
    g_most = most;
    g_relay_freely = relay;
}

void shutdown() { Engine::get().stop(); }

} // namespace direct
