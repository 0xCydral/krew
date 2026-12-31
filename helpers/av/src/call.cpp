#include "call.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <condition_variable>
#include <cstring>
#include <deque>
#include <map>
#include <memory>
#include <random>
#include <set>
#include <thread>

#include "congestion.hpp"
#include "dave.hpp"
#include "direct.hpp"
#include "doubled.hpp"
#include "json.hpp"
#include "notes.hpp"
#include "os.hpp"
#include "rtp.hpp"
#include "sound.hpp"
#include "video.hpp"
#include "voice.hpp"
#include "web.hpp"

namespace {

enum Flag { kVoice = 1, kSoundshare = 2, kPriority = 4 };
constexpr uint8_t kSilence[3] = {0xF8, 0xFF, 0xFE};
constexpr size_t kPayload = 1100;  // of a video packet, so that all of it fits 1200 bytes
constexpr size_t kKept = 1024;     // sent video packets kept to send again
constexpr double kCrowdedMs = 200;  // so much waiting to go out: the encoder leaves out pictures until it is less
constexpr double kHopelessMs = 500; // and with so much, pictures already made are thrown away

// The voice call and the share are two calls on one line: when the voice comes late, the share gives way.
std::atomic<int> g_active_shares{0};
std::mutex g_voice_m;
LateVoice g_voice;
std::atomic<uint64_t> g_voice_late{0};

void note_voice(int64_t rtt_us)
{
    std::lock_guard lock(g_voice_m);
    if (g_voice.note(rtt_us, now_us()) && g_active_shares.load() > 0) ++g_voice_late;
}

// Only in tests: a thread that is kept from running for 20 to 150 ms now and then, as on a busy computer.
class Hiccup {
  public:
    void maybe()
    {
        static const bool on = testing() && getenv("KREW_AV_TEST_PAUSE");
        if (!on) return;
        auto between = [&](int a, int b) { return std::uniform_int_distribution<int64_t>(a, b)(rng_) * 1000; };
        if (at_ && now_us() >= at_) sleep_us(between(20, 150));
        if (!at_ || now_us() >= at_) at_ = now_us() + between(450, 1100);
    }

  private:
    int64_t at_ = 0;
    std::mt19937 rng_{std::random_device{}()};
};

struct Server {
    std::string endpoint, server, channel, user, session, token;
    uint64_t group = 0;
    int rate = 64000;  // of a voice, as the channel has it
    int turn = 0;      // which of the app's calls this is; it is repeated with each state
};

// What the call plays, kept for the streams that are heard beside it. Only the thread of the speakers uses it.
struct CallSound {
    static constexpr size_t kSize = 2 * kRate;  // a second of stereo
    std::vector<float> ring = std::vector<float>(kSize);
    int64_t upto = 0;  // samples put in or emptied so far
    void add(int64_t at, const float* p, int frames)
    {
        int64_t from = at * 2, to = from + int64_t(frames) * 2;
        for (upto = std::max(upto, to - int64_t(kSize)); upto < to; ++upto) ring[size_t(upto) % kSize] = 0;
        for (int64_t i = from; i < to; ++i) ring[size_t(i) % kSize] += *p++;
    }
    void get(int64_t at, float* p, int frames) const
    {
        for (int64_t i = at * 2, to = i + int64_t(frames) * 2; i < to; ++i) *p++ = i < upto ? ring[size_t(i) % kSize] : 0;
    }
} g_call_sound;

// The voices of the others alone, for a share of ours: whoever plays them again is left out of it. The thread of the speakers
// puts in and that of the share takes out, each for some microseconds.
std::atomic<bool> g_voices_wanted{false};
std::mutex g_voices_m;
CallSound g_voices;

// The voices of one call, as one thing to be heard.
class Voices : public Source {
  public:
    // What somebody shows has a loudness of its own beside that of their voice.
    Voices(std::string id, bool stream) : id_(std::move(id)), stream_(stream)
    {
        if (stream_) doubled_ = std::make_unique<Doubled>();
    }
    bool mix(float* out, int frames, bool deaf) override
    {
        std::lock_guard lock(m_);
        if (stopped_) return true;
        all_.assign(size_t(frames) * 2, 0);
        if (stream_) {
            for (auto& [user, v] : voices_) {
                one_.assign(all_.size(), 0);
                v->mix(one_.data(), frames, 1);
                float gain = deaf ? 0 : sound::volume(user, stream_);
                for (size_t i = 0; i < all_.size(); ++i) out[i] += one_[i] * gain, all_[i] += gain > 0 ? one_[i] : 0;
            }
            // The call may be mixed after us, so the block before this one is compared; then it is there.
            if (doubled_ && !before_.empty()) {
                int n = int(before_.size() / 2);
                one_.resize(before_.size());
                g_call_sound.get(before_at_, one_.data(), n);
                doubled_->hear(one_.data(), before_.data(), n);
            }
            before_.swap(all_);
            before_at_ = sound::played();
            return true;
        }
        for (auto& [user, v] : voices_) {
            auto it = people_.find(user);
            if (it == people_.end()) it = people_.emplace(user, Level{}).first;
            one_.assign(all_.size(), 0);
            v->mix(one_.data(), frames, 1, &it->second.sum, sound::evens());
            float gain = deaf ? 0 : sound::volume(user, stream_);
            for (size_t i = 0; i < all_.size(); ++i) out[i] += one_[i] * gain, all_[i] += one_[i];
        }
        if (g_voices_wanted) {
            std::lock_guard voices(g_voices_m);
            g_voices.add(sound::played(), all_.data(), frames);
        }
        sound::said(one_, frames);  // the others hear us too
        for (size_t i = 0; i < all_.size(); ++i) all_[i] += one_[i];
        g_call_sound.add(sound::played(), all_.data(), frames);
        window_ += frames;
        if (window_ >= kRate / 10) report();
        return true;
    }
    void packet(const std::string& user, uint16_t seq, uint32_t time, const uint8_t* p, size_t n, int64_t now)
    {
        std::lock_guard lock(m_);
        people_.try_emplace(user);
        auto& v = voices_[user];
        if (!v) v = std::make_unique<Voice>(stream_);
        v->packet(seq, time, p, n, now);
    }
    // Now and then: whose stream carries the call's voices a second time; empty when none does. It is said
    // once, and then nothing is looked for any more.
    std::string look_for_doubles()
    {
        Doubled::Sounds sounds;
        {
            std::lock_guard lock(m_);
            if (!doubled_ || !doubled_->due()) return "";
            sounds = doubled_->take();
        }
        if (!doubled_->look(sounds)) return "";
        std::lock_guard lock(m_);
        say("call %s: the call's voices are in the stream, %.0f ms late", id_.c_str(), doubled_->delay_ms());
        doubled_.reset();
        return voices_.empty() ? "" : voices_.begin()->first;
    }
    void know(const std::string& user)
    {
        if (stream_) return;
        std::lock_guard lock(m_);
        people_.try_emplace(user);
    }
    void remove(const std::string& user)
    {
        std::lock_guard lock(m_);
        voices_.erase(user);
        people_.erase(user);
    }
    void clear()
    {
        std::lock_guard lock(m_);
        voices_.clear();
        people_.clear();
        window_ = 0;
        quiet_ = true;
    }
    void stop()
    {
        std::lock_guard lock(m_);
        stopped_ = true;
        voices_.clear();
        people_.clear();
    }

  private:
    struct Level {
        double sum = 0, shown = 0;  // sum of squares in this tenth of a second, and the smoothed level
    };
    // Ten times a second: each person's loudness before the person at the desk turns them down, fast
    // up and slower down; once when all is quiet, and then nothing until somebody speaks again.
    void report()
    {
        double div = double(window_) * 2.0;
        window_ = 0;
        std::map<std::string, int> values;
        bool any = false;
        for (auto& [user, lv] : people_) {
            double ms = lv.sum / div;
            lv.sum = 0;
            double db = 10.0 * std::log10(ms + 1e-12);
            int raw = std::clamp(int(100.0 + db * 100.0 / 60.0), 0, 100);
            lv.shown += (raw - lv.shown) * (raw > lv.shown ? 0.6 : 0.3);
            if (lv.shown < 0.4) lv.shown = 0;
            int v = std::clamp(int(std::lround(lv.shown)), 0, 100);
            values[user] = v;
            if (v > 0) any = true;
        }
        if (!any && quiet_) return;
        std::string all = "{";
        bool first = true;
        for (auto& [user, v] : values) {
            if (!first) all += ",";
            first = false;
            all += quote(user) + ":" + std::to_string(any ? v : 0);
        }
        all += "}";
        emit(Obj().s("on", "voices").s("id", id_).raw("all", all).done());
        quiet_ = !any;
    }
    std::mutex m_;
    std::string id_;
    const bool stream_;
    bool stopped_ = false, quiet_ = true;
    int window_ = 0;
    std::map<std::string, std::unique_ptr<Voice>> voices_;
    std::map<std::string, Level> people_;
    std::unique_ptr<Doubled> doubled_;  // of a stream; changed only by the call's own thread
    std::vector<float> all_, one_, before_;
    int64_t before_at_ = 0;
};

size_t wire_size(const Bytes& payload) { return payload.size() + 80; }  // with all headers, about

// Everything needed to send, shared with the microphone's and the encoder's threads.
struct Out {
    std::mutex m;
    SocketId udp = kNoSocket;
    bool ready = false;
    Cipher cipher;
    std::shared_ptr<Dave> dave;
    struct Stream {
        uint32_t ssrc = 0, rtx = 0, packets = 0, bytes = 0, last_time = 0;
        int64_t last_at = 0;   // when what last_time names was seen or heard
        int64_t sent_at = 0;
        uint16_t seq = 0, rtx_seq = 0;
    } audio, video;
    uint16_t transport = 0;
    struct Kept {
        uint16_t seq;
        uint32_t time = 0;
        bool marker = false;
        int64_t again = 0;
        Bytes payload;
        Codec codec = Codec::H264;
        int64_t at = 0;  // when the picture was made
    };
    std::vector<Kept> kept;
    std::string rid = "100";
};

uint64_t ntp_now()
{
    int64_t us = unix_us();
    return (uint64_t(us / 1000000) + 2208988800u) << 32 | uint64_t(double(us % 1000000) * 4294.967296);
}

std::string uuid()
{
    std::random_device r;
    uint32_t v[4] = {r(), (r() & 0xFFFF0FFF) | 0x4000, (r() & 0x3FFFFFFF) | 0x80000000, r()};
    char b[40];
    snprintf(b, sizeof b, "%08x-%04x-%04x-%04x-%04x%08x", v[0], v[1] >> 16, v[1] & 0xFFFF, v[2] >> 16, v[2] & 0xFFFF, v[3]);
    return b;
}

// In plain words, for the end of a call.
std::string words(int code)
{
    switch (code) {
    case 4004: return "Discord did not accept the call's key.";
    case 4006:
    case 4009: return "The call's session is no longer valid.";
    case 4011: return "The voice server was not found.";
    case 4014: return "You were disconnected from the call.";
    case 4017: return "This call needs end-to-end encryption that this program could not offer.";
    case 4021: return "Discord is limiting how often calls can be joined. Try again later.";
    case 4022: return "The call has ended.";
    default: return "The connection to the call was lost.";
    }
}

class Call : public Talker, public std::enable_shared_from_this<Call> {
  public:
    Call(std::string id, bool stream, bool own, Server s)
      : id_(std::move(id)), stream_(stream), own_(own), server_(std::move(s)), voices_(std::make_shared<Voices>(id_, stream))
    {
        out_.kept.resize(kKept);
    }
    ~Call() override
    {
        if (udp_ != kNoSocket) close_socket(udp_);
    }

    // `before` had the same id and is still saying goodbye; its last words must come first.
    void start(std::shared_ptr<Call> before)
    {
        auto self = shared_from_this();
        std::thread([self, before] {
            name_thread("av-call");
            quick_thread();
            int64_t from = now_ms();
            while (before && !before->ended() && !self->quit_) sleep_us(5000);
            if (int64_t waited = now_ms() - from; waited > 200) say("call %s: the one before took %lld ms to end", self->id_.c_str(), (long long)waited);
            self->run();
        }).detach();
    }

    // Runs `f` on the call's thread.
    void post(std::function<void()> f)
    {
        {
            std::lock_guard lock(posted_m_);
            posted_.push_back(std::move(f));
        }
        wake_.ring();
    }
    void move(Server s)
    {
        interrupt_ = true;
        post([this, s = std::move(s)] {
            server_ = s;
            moved_ = true;
            interrupt_ = false;
        });
    }
    void hang()
    {
        quit_ = interrupt_ = true;
        wake_.ring();
    }
    bool ended() const { return ended_; }

    void look(const std::string& user, bool on, int w, int h, bool rest);
    void share(Share::Plan plan, bool on);

    void voice(const uint8_t* opus, size_t size, uint32_t time, int level) override;
    void quiet(uint32_t time) override;

  private:
    enum class End { Again, Fresh, Over };
    struct Layer {
        uint32_t ssrc = 0, rtx = 0;
        int quality = 0, w = 0, h = 0;
        bool active = true;
    };
    struct User {
        uint32_t audio = 0;
        int flags = 0;
        bool talking = false;
        int64_t heard = 0;
        std::vector<Layer> layers;
        bool video = false;
    };
    struct Look {
        int w = 0, h = 0;
        uint32_t ssrc = 0, rtx = 0;
        std::unique_ptr<VideoIn> in;
        Codec codec = Codec::None;
        std::unique_ptr<Watcher> watcher;
        int64_t asked = 0;  // for a key picture, when last
        int asks = 0;       // and how often since the last picture that could be shown
        bool rest = false;  // nobody can see the window: none are sent to us, and the last one stays
        direct::Way way = direct::Way::Discord;
        bool loud = false;  // their sound comes directly too
        // One that comes directly from a friend does not rest: its sound comes the same way.
        bool resting() const { return rest && way == direct::Way::Discord; }
        std::shared_ptr<std::atomic<bool>> bad = std::make_shared<std::atomic<bool>>(false);
    };

    void run();
    void turn(int most_ms);
    void state(const char* what, const std::string& why = "", int code = 0);
    void link_down();
    void forget_server();
    void forget_user(const std::string& user);
    bool open_udp(const std::string& ip, int port);
    void text(int op, const std::string& d);
    void handle(const Json& j);
    void handle_binary(const uint8_t* p, size_t n);
    void session_description(const Json& d);
    void video_state(const Json& d);
    void datagram(uint8_t* p, size_t n);
    void rtp(uint8_t* p, size_t n, const Rtp& h);
    void rtcp(const uint8_t* p, size_t n);
    void video_packet(const Rtp& h, const uint8_t* payload);
    void frames(const std::string& user, Look& k);
    void timers();
    void talking(const std::string& user, bool on);
    void choose(const std::string& user);
    void send_wants();
    void ask_anew();
    void announce_video();
    void sharing(const std::string& what, bool on, const std::string& why = "");
    void send_rtp(Out::Stream& s, int type, bool marker, uint16_t seq, uint32_t time, const uint8_t* ext, size_t ext_size,
                  const uint8_t* head, size_t head_size, const uint8_t* p, size_t n);
    void send_audio(const uint8_t* opus, size_t size, uint32_t time, int level, bool plain);
    void send_video(const uint8_t* p, size_t n, bool key, int64_t at);
    size_t send_video_packet(const Out::Kept& k, bool again);
    void send_rtcp(Bytes b);
    void start_desktop_sound(const std::string& source);
    void stop_desktop_sound();
    void start_pacer();
    void stop_pacer();
    void clear_pacer();
    void pacer_loop();
    void set_share_active(bool on);
    void apply_rate();
    void direct_tick();
    void start_direct();
    void end_direct(const std::string& user, Look& k);
    void direct_way(const std::string& user, direct::Way way);
    void look_at_encoder(int64_t now);

    const std::string id_;
    const bool stream_, own_;
    Server server_;
    std::atomic<bool> quit_{false}, interrupt_{false}, ended_{false};
    bool moved_ = false;
    Wake wake_;
    std::mutex posted_m_;
    std::vector<std::function<void()>> posted_;

    // the gateway
    std::unique_ptr<web::Socket> ws_;
    enum class Step { Hello, Ready, Discover, Description, Up, Resume } step_ = Step::Hello, step_told_ = Step(-1);
    int64_t step_at_ = 0;
    bool resumable_ = false, was_up_ = false, told_up_ = false, secure_ = false;
    int64_t seq_ack_ = -1;
    int beat_every_ = 0;
    int64_t beat_at_ = 0, beat_seen_ = 0;
    int tries_ = 0;
    int64_t up_since_ = 0;

    // the media line
    SocketId udp_ = kNoSocket;
    std::string mode_;
    int64_t discover_at_ = 0, ping_at_ = 0, ping_emit_at_ = 0;
    std::array<int64_t, 16> pings_{};  // when the last ones went out; on a full line several are under way
    uint32_t ping_number_ = 0;
    int rtt_ = 80;
    Out out_;
    Congestion cc_;
    uint64_t voice_late_ = 0;
    Hiccup hiccup_;
    bool share_counted_ = false;

    struct Paced {
        bool again = false;
        Out::Kept pkt;
        uint64_t frame_id = 0;
        int64_t enqueued_us = 0;
    };
    std::mutex pacer_m_;
    std::condition_variable pacer_cv_;
    std::deque<Paced> pacer_rtx_, pacer_vid_;
    size_t pacer_waiting_ = 0;  // bytes in both
    Pacer pacer_;
    std::atomic<int> target_bps_{Congestion::kStartRate};
    std::atomic<bool> crowded_{false}, was_crowded_{false};
    std::atomic<int> pictures_{0}, picture_bytes_{0}, stalls_{0}, stalled_ms_{0};  // since looked_at_
    int64_t looked_at_ = 0;
    unsigned line_looks_ = 0;
    double ask_more_ = 1;
    uint64_t next_frame_id_ = 1;
    uint64_t pacer_active_fid_ = 0;
    bool pacer_stop_ = true;
    std::atomic<bool> pacer_need_key_{false};
    int64_t last_pacer_key_ = 0;
    std::thread pacer_thread_;

    std::shared_ptr<Dave> dave_;
    std::shared_ptr<Voices> voices_;
    std::atomic<int> speaking_want_{0};
    int speaking_said_ = -1;
    std::atomic<int64_t> spoke_at_{0};

    std::map<std::string, User> users_;
    std::map<uint32_t, std::string> audio_of_;
    struct Early {
        int64_t at;
        Bytes packet;
    };
    std::deque<Early> early_;  // came before we knew whose it is
    std::map<uint32_t, Report> reports_;
    Arrivals arrivals_;
    uint32_t arrivals_media_ = 0;
    int64_t report_at_ = 0, sender_at_ = 0, arrivals_at_ = 0;
    std::map<std::string, Look> looks_;
    bool wants_dirty_ = false;

    std::unique_ptr<Share> share_;
    std::string codec_list();
    void agreed(const Json& d);
    bool codecs_told_ = false;                     // the card's codecs, once they are known
    Codec agreed_ = Codec::H264;                   // by the server's word
    std::atomic<Codec> sent_codec_{Codec::H264};   // what the share really sends
    Codec dave_codec_ = Codec::H264;               // with out_.m held
    int refused_ = 0;
    int64_t refused_since_ = 0;
    int mirror_w_ = 0, mirror_h_ = 0;
    std::shared_ptr<direct::Direct> direct_;
    int64_t direct_at_ = 0;
    std::shared_ptr<Feed> feed_;  // our screen's pictures, for those who watch directly
    uint64_t share_number_ = 0;
    std::atomic<int> sound_loss_{3};
    std::atomic<bool> sound_stop_{true};
    std::thread sound_thread_;
    int want_quality_ = 100;
    double want_pixels_ = 0;
};

void Call::state(const char* what, const std::string& why, int code)
{
    Obj o;
    o.s("on", "call").s("id", id_).s("state", what);
    if (server_.turn) o.i("turn", server_.turn);
    secure_ = dave_ && dave_->secure();
    if (!strcmp(what, "up")) {
        o.b("secure", secure_);
        told_up_ = true;
    }
    if (!strcmp(what, "ended")) o.s("why", why).i("code", code);
    emit(o.done());
}

// ---- the thread

void Call::run()
{
    state("joining");
    if (!stream_) sound::add_talker(shared_from_this());
    if (!own_) sound::add(voices_);
    start_direct();
    std::string why;
    int code = 0;
    while (!quit_) {
        if (std::exchange(moved_, false)) {
            if (std::exchange(told_up_, false)) state("again");
            forget_server();
            tries_ = 0;
        }
        if (!stream_) sound::set_rate(server_.rate);
        ws_ = std::make_unique<web::Socket>();
        std::string endpoint = server_.endpoint;
        if (endpoint.find("://") == std::string::npos) endpoint = "wss://" + endpoint;
        std::string url = endpoint + "/?v=9", failed;
        code = 0;
        if (ws_->open(url, interrupt_, failed)) {
            step_ = Step::Hello;
            step_at_ = now_ms();
            beat_every_ = 0;
            // The server's first word often comes with the answer to the connection and is read already: waiting for the
            // socket would then take the whole second.
            turn(0);
            while (!quit_ && !moved_ && !ws_->code()) turn(1000);
            code = ws_->code();
        }
        else say("call %s: %s", id_.c_str(), failed.c_str());
        if (quit_ || moved_) {
            if (moved_ && ws_) ws_->close(1000);
            continue;
        }
        link_down();
        say("call %s: lost, code %d", id_.c_str(), code);

        static const std::set<int> over{4004, 4011, 4012, 4014, 4016, 4017, 4021, 4022};
        bool invalid = code == 4006 || code == 4009;
        if (over.contains(code) || (invalid && !resumable_)) {
            why = words(code);
            break;
        }
        if (now_ms() - up_since_ > 60000 && up_since_) tries_ = 0;
        if (++tries_ > (was_up_ ? 8 : 4)) {
            why = was_up_ ? words(0) : "The voice server could not be reached.";
            break;
        }
        if (std::exchange(told_up_, false)) state("again");
        if (invalid || tries_ > 3) {
            resumable_ = false;
            forget_server();
        }
        up_since_ = 0;
        // Sound may still flow while the gateway is away, so the waiting goes on serving it.
        int64_t until = now_ms() + (tries_ == 1 || invalid ? 50 : std::min(8000, 500 << tries_));
        while (!quit_ && !moved_ && now_ms() < until) turn(int(until - now_ms()));
    }

    if (!stream_) sound::remove_talker(this);
    voices_->stop();
    sound::remove(voices_.get());
    if (share_) sharing(share_->plan().what, false);
    share_.reset();
    set_share_active(false);
    stop_pacer();
    sound_stop_ = true;
    if (sound_thread_.joinable()) sound_thread_.join();
    if (ws_ && quit_) ws_->close(1000);
    forget_server();
    looks_.clear();
    ws_.reset();
    if (direct_) direct_->stop();
    direct_.reset();
    state("ended", quit_ ? "" : why, quit_ ? 0 : code);
    ended_ = true;
}

void Call::start_direct()
{
    std::weak_ptr<Call> self = weak_from_this();
    direct::Sink sink;
    sink.way = [self](const std::string& user, direct::Way way) {
        if (auto c = self.lock()) c->post([c = c.get(), user, way] { c->direct_way(user, way); });
    };
    sink.frame = [self](const std::string& user, Codec codec, Frame frame) {
        auto c = self.lock();
        if (!c) return;
        c->post([c = c.get(), user, codec, f = std::make_shared<Frame>(std::move(frame))] {
            auto k = c->looks_.find(user);
            if (k == c->looks_.end() || !k->second.watcher) return;
            if (k->second.way == direct::Way::Discord) {
                // We look anew, or Discord's took over: the direct side does not know it yet.
                if (c->direct_) c->direct_->let_go(user, false);
                return;
            }
            k->second.watcher->frame(codec, std::move(*f));
        });
    };
    sink.loud = [self](const std::string& user, bool on) {
        if (auto c = self.lock()) c->post([c = c.get(), user, on] {
            auto k = c->looks_.find(user);
            if (k == c->looks_.end() || k->second.loud == on) return;
            k->second.loud = on;
            c->voices_->remove(user);  // another stream of sound, with a clock of its own
            c->wants_dirty_ = true;
        });
    };
    sink.sound = [self](const std::string& user, uint16_t number, uint32_t time, Bytes opus) {
        auto c = self.lock();
        if (!c) return;
        c->post([c = c.get(), user, number, time, b = std::move(opus)] {
            auto k = c->looks_.find(user);
            if (k != c->looks_.end() && k->second.loud) c->voices_->packet(user, number, time, b.data(), b.size(), now_us());
        });
    };
    direct_ = std::make_shared<direct::Direct>(id_, own_, server_.user, std::move(sink));
    direct_->start();
}

// The pictures of this user come another way now. The last one stands until that way brings one.
void Call::direct_way(const std::string& user, direct::Way way)
{
    auto it = looks_.find(user);
    if (it == looks_.end() || it->second.way == way) return;
    auto& k = it->second;
    k.way = way;
    k.in.reset();
    k.asked = 0;
    k.asks = 0;
    wants_dirty_ = true;
}

// They show nothing any more: what is still under way from there belongs to nobody.
void Call::end_direct(const std::string& user, Look& k)
{
    if (k.way == direct::Way::Discord) return;
    k.way = direct::Way::Discord;
    k.loud = false;
    if (direct_) direct_->let_go(user, false);
}

// What the direct side needs to know, once a turn.
void Call::direct_tick()
{
    int64_t now = now_ms();
    if (!direct_ || now < direct_at_) return;
    direct_at_ = now + 50;
    direct::View v;
    v.up = step_ == Step::Up && dave_ && dave_->secure();
    if (v.up) {
        std::array<uint8_t, 32> k{};
        if (dave_->epoch_authenticator(k.data())) v.keys.push_back(k);
    }
    if (share_) v.feed = feed_;
    v.sound = feed_ && !sound_stop_;
    // In the call itself people only find each other, so that who shares knows whom it reaches.
    for (auto& [user, k] : looks_)
        if (stream_ && k.watcher && k.w > 0 && k.h > 0) v.looks.insert(user);
    for (auto& [user, u] : users_) v.users.insert(user);
    v.scope = server_.channel + "/" + server_.server;
    direct_->set(std::move(v));
}

void Call::turn(int most)
{
    int64_t now = now_ms();
    int wait = most;
    auto due = [&](int64_t at) { wait = std::clamp(int(at - now), 0, wait); };
    bool line = ws_ && !ws_->code() && ws_->fd() != kNoSocket;
    if (line && beat_every_) due(beat_at_);
    if (udp_ != kNoSocket) {
        bool watching = false, talking_now = false;
        for (auto& [u, k] : looks_) watching |= k.ssrc != 0 && !k.resting();
        for (auto& [u, x] : users_) talking_now |= x.talking;
        if (step_ == Step::Discover) due(discover_at_);
        if (watching) wait = std::min(wait, 20);
        else if (share_ || (!stream_ && g_active_shares.load() > 0)) wait = std::min(wait, 50);
        else if (talking_now) wait = std::min(wait, 100);
    }
    Poll p[3] = {{wake_.fd(), kPollIn, 0}, {udp_, kPollIn, 0}, {line ? ws_->fd() : kNoSocket, kPollIn, 0}};
    int n = poll_sockets(p, 3, wait);
    if (n > 0 && p[0].revents) {
        wake_.clear();
        std::vector<std::function<void()>> todo;
        {
            std::lock_guard lock(posted_m_);
            todo.swap(posted_);
        }
        for (auto& f : todo) f();
        if (quit_ || moved_) return;
    }
    if (n > 0 && p[1].revents && udp_ != kNoSocket) {
        uint8_t b[2048];
        for (int i = 0; i < 400; ++i) {
            long got = recv_nowait(udp_, b, sizeof b);
            if (got < 0) break;
            datagram(b, size_t(got));
        }
    }
    if (line) {
        Bytes b;
        for (int i = 0; i < 100 && !ws_->code(); ++i) {
            auto got = ws_->take(b);
            if (got == web::Socket::Text) {
                Json j;
                if (Json::parse({reinterpret_cast<char*>(b.data()), b.size()}, j)) handle(j);
            }
            else if (got == web::Socket::Binary) handle_binary(b.data(), b.size());
            else break;
        }
    }
    timers();
    direct_tick();
}

void Call::text(int op, const std::string& d)
{
    if (!ws_ || ws_->code() || ws_->fd() == kNoSocket) return;
    std::string s = "{\"op\":" + std::to_string(op) + ",\"d\":" + d + "}";
    ws_->send(s.data(), s.size(), true);
}

// The gateway is gone; the media line may live on until we know better.
void Call::link_down()
{
    ws_.reset();
    speaking_said_ = -1;
    if (step_ != Step::Up && step_ != Step::Resume && step_ != Step::Hello) resumable_ = false;
}

void Call::forget_user(const std::string& user)
{
    auto it = users_.find(user);
    if (it == users_.end()) return;
    talking(user, false);
    if (it->second.video) emit(Obj().s("on", "video").s("id", id_).s("user", user).b("is", false).i("w", 0).i("h", 0).done());
    std::erase_if(audio_of_, [&](auto& a) { return a.second == user; });
    voices_->remove(user);
    if (auto k = looks_.find(user); k != looks_.end()) {
        end_direct(user, k->second);
        k->second.ssrc = k->second.rtx = 0;
        k->second.in.reset();
        k->second.watcher.reset();
    }
    users_.erase(it);
}

void Call::forget_server()
{
    clear_pacer();
    {
        std::lock_guard lock(out_.m);
        out_.ready = false;
        out_.udp = kNoSocket;
        out_.dave.reset();
        for (auto& k : out_.kept) k = {};
    }
    if (udp_ != kNoSocket) close_socket(udp_);
    udp_ = kNoSocket;
    while (!users_.empty()) forget_user(users_.begin()->first);
    talking(server_.user, false);
    voices_->clear();
    audio_of_.clear();
    early_.clear();
    reports_.clear();
    arrivals_ = {};
    dave_.reset();
    resumable_ = false;
    seq_ack_ = -1;
    speaking_said_ = -1;
    want_quality_ = 100;
    want_pixels_ = 0;
    pings_ = {};
    cc_.restart();  // another server has another clock and another way there
    if (!stream_) {
        std::lock_guard lock(g_voice_m);
        g_voice = {};
    }
}

// ---- the gateway

void Call::handle(const Json& j)
{
    if (j.has("seq")) seq_ack_ = int64_t(j.num("seq"));
    auto& d = j["d"];
    switch (j.integer("op", -1, -1, 1000)) {
    case 8: {
        beat_every_ = d.integer("heartbeat_interval", 5000, 100, 600000);
        beat_every_ = std::min(beat_every_, 15000);
        beat_at_ = now_ms() + beat_every_ / 2;
        beat_seen_ = now_ms();
        if (resumable_) {
            step_ = Step::Resume;
            text(7, Obj().s("server_id", server_.server).s("channel_id", server_.channel).s("session_id", server_.session)
                        .s("token", server_.token).i("seq_ack", seq_ack_).done());
        }
        else {
            forget_server();
            step_ = Step::Ready;
            std::string streams = own_ || !stream_
                ? "[" + Obj().s("type", own_ ? "screen" : "video").s("rid", "100").i("quality", 100).done() + "]" : "[]";
            text(0, Obj().s("server_id", server_.server).s("channel_id", server_.channel).s("user_id", server_.user)
                        .s("session_id", server_.session).s("token", server_.token).b("video", true).raw("streams", streams)
                        .i("max_dave_protocol_version", Dave::newest()).done());
        }
        step_at_ = now_ms();
        break;
    }
    case 2: {
        if (step_ != Step::Ready) break;
        std::vector<std::string> modes;
        for (auto& m : d["modes"].list) modes.push_back(m.text());
        auto mode = Cipher::pick(modes);
        uint32_t ssrc = uint32_t(d.num("ssrc"));
        if (!mode || !open_udp(d.str("ip"), d.integer("port", 0, 0, 65535))) {
            say("call %s: no usable media line", id_.c_str());
            text(32, "{}");
            ws_->close(1000);
            break;
        }
        mode_ = mode;
        {
            std::lock_guard lock(out_.m);
            out_.audio = {};
            out_.video = {};
            out_.audio.ssrc = ssrc;
            out_.video.ssrc = ssrc + 1;
            out_.video.rtx = ssrc + 2;
            if (auto& s = d["streams"].list; !s.empty()) {
                out_.video.ssrc = uint32_t(s[0].num("ssrc", ssrc + 1));
                out_.video.rtx = uint32_t(s[0].num("rtx_ssrc", out_.video.ssrc + 1));
                out_.rid = s[0].str("rid", "100").substr(0, 16);
            }
            std::random_device r;
            out_.audio.seq = uint16_t(r());
            out_.video.seq = uint16_t(r());
            out_.video.rtx_seq = uint16_t(r());
        }
        step_ = Step::Discover;
        step_at_ = now_ms();
        discover_at_ = 0;
        break;
    }
    case 4: session_description(d); break;
    case 14: agreed(d); break;
    case 3: beat_at_ = 0; break;
    case 6: beat_seen_ = now_ms(); break;
    case 9:
        if (step_ != Step::Resume) break;
        step_ = Step::Up;
        up_since_ = now_ms();
        state("up");
        if (share_) announce_video();
        wants_dirty_ = true;
        break;
    case 5: {
        std::string user = d.str("user_id");
        uint32_t ssrc = uint32_t(d.num("ssrc"));
        if (user.empty() || user == server_.user || users_.size() > 5000) break;
        auto& u = users_[user];
        voices_->know(user);
        u.flags = d.integer("speaking", 0, 0, 255);
        if (ssrc && ssrc != u.audio) {
            if (u.audio) audio_of_.erase(u.audio);
            u.audio = ssrc;
            audio_of_[ssrc] = user;
        }
        if (!u.flags) talking(user, false);
        break;
    }
    case 11:
        for (auto& u : d["user_ids"].list) {
            if (u.text().empty() || u.text() == server_.user || users_.size() > 5000) continue;
            users_[u.text()];
            voices_->know(u.text());
            if (dave_) dave_->joined(u.text());
        }
        break;
    case 12: video_state(d); break;
    case 13:
        forget_user(d.str("user_id"));
        if (dave_) dave_->left(d.str("user_id"));
        break;
    case 15: {
        uint32_t mine;
        {
            std::lock_guard lock(out_.m);
            mine = out_.video.ssrc;
        }
        std::string key = std::to_string(mine);
        want_quality_ = d.has(key) ? d.integer(key, 100, 0, 100) : d.integer("any", want_quality_, 0, 100);
        want_pixels_ = d["pixelCounts"].num(key, 0);
        if (share_) share_->want(want_quality_, want_pixels_);
        break;
    }
    case 21: if (dave_) dave_->prepare_transition(d.integer("transition_id", 0, 0, 65535), d.integer("protocol_version", 0, 0, 65535)); break;
    case 22:
        if (dave_) dave_->execute_transition(d.integer("transition_id", 0, 0, 65535));
        ask_anew();
        break;
    case 24: if (dave_) dave_->prepare_epoch(int64_t(d.num("epoch", 1)), d.integer("protocol_version", 1, 0, 65535)); break;
    default: break;
    }
    if (step_ == Step::Up && dave_ && dave_->secure() != secure_) state("up");
}

void Call::handle_binary(const uint8_t* p, size_t n)
{
    if (n < 3) return;
    seq_ack_ = be16(p);
    int op = p[2];
    p += 3;
    n -= 3;
    if (!dave_) {
        // The external sender may come before the session description.
        dave_ = std::make_shared<Dave>(server_.group, server_.user,
            [this](int o, const std::string& d) { text(o, d); },
            [this](int o, const uint8_t* data, size_t size) {
                Bytes b(size + 1);
                b[0] = uint8_t(o);
                memcpy(&b[1], data, size);
                if (ws_ && !ws_->code()) ws_->send(b.data(), b.size(), false);
            });
        for (auto& [user, u] : users_) dave_->joined(user);
    }
    if (op == 25) dave_->external_sender(p, n);
    else if (op == 27) dave_->proposals(p, n);
    else if (op == 29 && n >= 2) dave_->commit(be16(p), p + 2, n - 2);
    else if (op == 30 && n >= 2) dave_->welcome(be16(p), p + 2, n - 2);
    if (op >= 29) ask_anew();
    if (step_ == Step::Up && dave_->secure() != secure_) state("up");
}

void Call::session_description(const Json& d)
{
    auto& key = d["secret_key"].list;
    if (step_ == Step::Up && key.empty()) return;
    if (step_ != Step::Description && step_ != Step::Up) return;
    uint8_t k[32];
    if (key.size() != 32) {
        say("call %s: no usable key", id_.c_str());
        ws_->close(1000);
        return;
    }
    for (int i = 0; i < 32; ++i) k[i] = uint8_t(key[size_t(i)].n);
    if (!dave_) {
        uint8_t none[3] = {uint8_t(std::max<int64_t>(seq_ack_, 0) >> 8), uint8_t(std::max<int64_t>(seq_ack_, 0)), 0};
        int64_t ack = seq_ack_;
        handle_binary(none, 3);
        seq_ack_ = ack;
    }
    bool good;
    {
        std::lock_guard lock(out_.m);
        good = out_.cipher.set(d.str("mode", mode_), k);
        dave_->codec(out_.audio.ssrc, Codec::Opus);
        dave_->codec(out_.video.ssrc, dave_codec_ = Codec::H264);
        out_.dave = dave_;
        out_.udp = udp_;
        out_.ready = good;
    }
    if (!good) {
        ws_->close(1000);
        return;
    }
    for (auto& [user, u] : users_) dave_->joined(user);
    dave_->begin(d.integer("dave_protocol_version", 0, 0, 65535));
    agreed(d);
    step_ = Step::Up;
    resumable_ = was_up_ = true;
    up_since_ = now_ms();
    // The server wants to hear of both kinds before any packet comes or goes.
    text(5, Obj().i("speaking", 0).i("delay", 0).i("ssrc", out_.audio.ssrc).done());
    speaking_said_ = 0;
    announce_video();
    wants_dirty_ = true;
    ping_at_ = 0;
    report_at_ = sender_at_ = now_ms() + 1000;
    state("up");
}

void Call::announce_video()
{
    uint32_t audio, video, rtx;
    std::string rid;
    {
        std::lock_guard lock(out_.m);
        audio = out_.audio.ssrc;
        video = out_.video.ssrc;
        rtx = out_.video.rtx;
        rid = out_.rid;
    }
    if (!share_) {
        text(12, Obj().i("audio_ssrc", audio).i("video_ssrc", 0).i("rtx_ssrc", 0).raw("streams", "[]").done());
        return;
    }
    Share::Plan p = share_->plan();
    int most_w = p.w > 0 ? p.w : 3840, most_h = p.h > 0 ? p.h : 2160;
    cc_.set_ceiling(share_natural_rate(most_w, most_h, p.fps));
    apply_rate();
    std::string s = Obj().s("type", "video").s("rid", rid).i("ssrc", video).b("active", true).i("quality", 100).i("rtx_ssrc", rtx)
                        .i("max_bitrate", cc_.ceiling_bps()).i("max_framerate", p.fps)
                        .raw("max_resolution", Obj().s("type", "fixed").i("width", most_w).i("height", most_h).done()).done();
    text(12, Obj().i("audio_ssrc", audio).i("video_ssrc", video).i("rtx_ssrc", rtx).raw("streams", "[" + s + "]").done());
    share_->want(want_quality_, want_pixels_);
    share_->need_key();
}

void Call::video_state(const Json& d)
{
    std::string user = d.str("user_id");
    if (user.empty() || user == server_.user || users_.size() > 5000) return;
    auto& u = users_[user];
    voices_->know(user);
    uint32_t audio = uint32_t(d.num("audio_ssrc"));
    if (audio && audio != u.audio) {
        if (u.audio) audio_of_.erase(u.audio);
        u.audio = audio;
        audio_of_[audio] = user;
    }
    u.layers.clear();
    for (auto& s : d["streams"].list) {
        Layer l;
        l.ssrc = uint32_t(s.num("ssrc"));
        l.rtx = uint32_t(s.num("rtx_ssrc", l.ssrc + 1));
        l.quality = s.integer("quality", 100, 0, 100);
        l.active = s.flag("active", true);
        l.w = s["max_resolution"].integer("width", 0, 0, 16384);
        l.h = s["max_resolution"].integer("height", 0, 0, 16384);
        if (l.ssrc && l.active && u.layers.size() < 8) u.layers.push_back(l);
    }
    uint32_t main = uint32_t(d.num("video_ssrc"));
    if (main && u.layers.empty() && d["streams"].list.empty()) u.layers.push_back({main, main + 1, 100, 0, 0, true});
    bool on = main && !u.layers.empty();
    if (!on) u.layers.clear();
    if (on || u.video) {
        int w = 0, h = 0;
        for (auto& l : u.layers)
            if (l.w > w) w = l.w, h = l.h;
        emit(Obj().s("on", "video").s("id", id_).s("user", user).b("is", on).i("w", w).i("h", h).done());
    }
    u.video = on;
    wants_dirty_ = true;
    choose(user);
}

// ---- looking at people

void Call::look(const std::string& user, bool on, int w, int h, bool rest)
{
    if (user == server_.user) {
        // What we show ourselves, straight from the camera.
        mirror_w_ = on ? w : 0;
        mirror_h_ = on ? h : 0;
        if (share_) share_->mirror(on, "call:" + id_ + ":" + user, w, h);
        return;
    }
    if (!on) {
        if (looks_.erase(user)) wants_dirty_ = true;
        return;
    }
    auto& k = looks_[user];
    k.w = w;
    k.h = h;
    if (std::exchange(k.rest, rest) != rest && k.way == direct::Way::Discord) {
        // It goes on with a whole picture, asked for at once.
        k.in.reset();
        k.asks = 0;
        k.asked = 0;
    }
    if (k.watcher) k.watcher->size(w, h);
    choose(user);
}

void Call::choose(const std::string& user)
{
    wants_dirty_ = true;
    auto it = looks_.find(user);
    if (it == looks_.end()) return;
    auto& k = it->second;
    auto u = users_.find(user);
    const Layer* best = nullptr;
    if (u != users_.end())
        for (auto& l : u->second.layers) {
            bool small = k.h > 0 && k.h <= 360;
            if (!best || (small ? l.quality < best->quality : l.quality > best->quality)) best = &l;
        }
    if (!best) {
        end_direct(user, k);
        k.ssrc = k.rtx = 0;
        k.in.reset();
        k.watcher.reset();
        return;
    }
    if (k.ssrc == best->ssrc) return;
    k.ssrc = best->ssrc;
    k.rtx = best->rtx;
    k.in.reset();
    k.asks = 0;
    k.asked = 0;
    if (k.watcher) return;
    auto bad = k.bad;
    k.watcher = std::make_unique<Watcher>("call:" + id_ + ":" + user, k.w, k.h, [bad] { *bad = true; },
        [id = id_, user](int w, int h) {
            emit(Obj().s("on", "video").s("id", id).s("user", user).b("is", true).i("w", w).i("h", h).done());
        });
}

// What came until now could perhaps not be read; now it can.
void Call::ask_anew()
{
    for (auto& [user, k] : looks_)
        if (!k.in || k.in->waiting()) k.asks = 0;
}

void Call::send_wants()
{
    // Sound counts as well: "any" at 0 would keep everybody's voice away. So all is wanted but the
    // pictures that nobody here looks at.
    Obj o, pixels;
    o.i("any", 100);
    for (auto& [user, u] : users_) {
        auto look = looks_.find(user);
        for (auto& l : u.layers)
            if (look == looks_.end() || look->second.ssrc != l.ssrc || look->second.resting()) o.i(std::to_string(l.ssrc), 0);
        if (look != looks_.end() && look->second.loud && u.audio) o.i(std::to_string(u.audio), 0);
    }
    for (auto& [user, k] : looks_) {
        if (!k.ssrc || k.resting()) continue;
        if (k.way == direct::Way::Direct) {
            o.i(std::to_string(k.ssrc), 0);
            continue;
        }
        o.i(std::to_string(k.ssrc), 100);
        if (k.w > 0 && k.h > 0) pixels.i(std::to_string(k.ssrc), int64_t(k.w) * k.h);
    }
    o.raw("pixelCounts", pixels.done());
    text(15, o.done());
}

// ---- packets in

bool Call::open_udp(const std::string& ip, int port)
{
    if (udp_ != kNoSocket) close_socket(udp_);
    // Smaller send buffer for pictures so stale video never piles up in the OS queue.
    udp_ = open_udp_socket(ip, port, stream_ ? 65536 : (1 << 20));
    return udp_ != kNoSocket;
}

// What we take, and what we could send: the server picks for each of us the first that everybody else takes, and says so
// (session_description, and again whenever somebody comes or goes). Only for one's own screen the card's better ones count.
std::string Call::codec_list()
{
    auto better = own_ ? card_codecs() : std::vector<Codec>();
    codecs_told_ = !better.empty();
    std::vector<Codec> order = better;
    for (auto& c : kVideoCodecs)
        if (std::find(order.begin(), order.end(), c.codec) == order.end()) order.push_back(c.codec);
    std::string out = "[" + Obj().s("name", "opus").s("type", "audio").i("priority", 1000).i("payload_type", kOpusType).done();
    int place = 0;
    for (Codec codec : order) {
        auto& c = codec_info(codec);
        if (!can_decode(codec)) continue;
        ++place;
        bool send = c.encode || std::find(better.begin(), better.end(), codec) != better.end();
        out += "," + Obj().s("name", c.name).s("type", "video").i("priority", 1000 * place).i("payload_type", c.type)
                         .i("rtx_payload_type", c.rtx).b("encode", send).b("decode", true).done();
    }
    return out + "]";
}

void Call::agreed(const Json& d)
{
    std::string name = d.str("video_codec");
    if (name.empty()) return;
    Codec codec = Codec::H264;
    if (own_)
        for (Codec c : card_codecs())
            if (name == codec_info(c).name) codec = c;
    if (codec == agreed_) return;
    say("call %s: pictures go in %s now", id_.c_str(), codec_info(codec).name);
    agreed_ = codec;
    refused_ = 0;
    if (share_) share_->set_codec(codec);
}

void Call::datagram(uint8_t* p, size_t n)
{
    if (n == 74 && be16(p) == 2 && be16(p + 2) == 70) {
        if (step_ != Step::Discover) return;
        std::string address(reinterpret_cast<char*>(p + 8), strnlen(reinterpret_cast<char*>(p + 8), 64));
        int port = be16(p + 72);
        step_ = Step::Description;
        step_at_ = now_ms();
        text(1, Obj().s("protocol", "udp")
                    .raw("data", Obj().s("address", address).i("port", port).s("mode", mode_).done())
                    .raw("codecs", codec_list()).s("rtc_connection_id", uuid()).raw("experiments", "[]").done());
        return;
    }
    if (n == 8 && be32(p) == 0x1337F00D) {
        uint32_t number = be32(p + 4);
        int64_t& sent = pings_[number % pings_.size()];
        if (ping_number_ - number >= pings_.size() || !sent) return;
        int64_t took = now_us() - sent;
        sent = 0;
        rtt_ = int(took / 1000);
        cc_.set_rtt(rtt_);
        if (!stream_) note_voice(took);
        int64_t ms = now_ms();
        if (!ping_emit_at_ || ms >= ping_emit_at_) {
            ping_emit_at_ = ms + 5000;
            emit(Obj().s("on", "ping").s("id", id_).i("ms", rtt_).done());
        }
        return;
    }
    if (is_rtcp(p, n)) {
        size_t size;
        {
            std::lock_guard lock(out_.m);
            size = out_.ready ? out_.cipher.open(p, n, 8) : 0;
        }
        if (size) rtcp(p, size);
        return;
    }
    size_t clear = rtp_clear(p, n);
    if (!clear) return;
    size_t size;
    {
        std::lock_guard lock(out_.m);
        size = out_.ready ? out_.cipher.open(p, n, clear) : 0;
    }
    Rtp h;
    if (size && rtp_parse(p, size, h)) rtp(p, size, h);
}

void Call::rtp(uint8_t* p, size_t n, const Rtp& h)
{
    int64_t now = now_us();
    if (h.transport >= 0) {
        arrivals_.packet(uint16_t(h.transport), now);
        arrivals_media_ = h.ssrc;
    }
    if (h.type != kOpusType) {
        video_packet(h, p + h.at);
        return;
    }
    auto who = audio_of_.find(h.ssrc);
    if (who == audio_of_.end()) {
        while (!early_.empty() && (now - early_.front().at > 2000000 || early_.size() >= 100)) early_.pop_front();
        early_.push_back({now, Bytes(p, p + n)});
        return;
    }
    if (reports_.size() < 200) reports_[h.ssrc].packet(h, kRate, now);
    if (h.size == 0 || own_) return;
    const std::string& user = who->second;
    if (auto k = looks_.find(user); k != looks_.end() && k->second.loud) return;  // it comes directly
    const uint8_t* opus = p + h.at;
    size_t size = h.size;
    Bytes plain;
    if (!dave_ || !dave_->decrypt(user, false, opus, size, plain)) return;
    opus = plain.data();
    size = plain.size();
    auto& u = users_[user];
    voices_->know(user);
    if (is_silence(opus, size)) talking(user, false);
    else {
        u.heard = now / 1000;
        int flags = h.speaker > 0 ? h.speaker : u.flags;
        if (!stream_ && !(flags & kSoundshare)) talking(user, true);
    }
    voices_->packet(user, h.seq, h.time, opus, size, now);
}

void Call::talking(const std::string& user, bool on)
{
    static const std::string nobody;
    if (user != server_.user) {
        auto it = users_.find(user);
        if (it == users_.end() || it->second.talking == on) return;
        it->second.talking = on;
    }
    else {
        // Our own; the flag lives with the microphone's thread.
        if (on || !(speaking_want_.exchange(0))) return;
    }
    emit(Obj().s("on", "talk").s("id", id_).s("user", user).b("is", on).done());
}

void Call::video_packet(const Rtp& h, const uint8_t* payload)
{
    for (auto& [user, k] : looks_) {
        if (!k.ssrc || (h.ssrc != k.ssrc && h.ssrc != k.rtx)) continue;
        if (k.resting()) return;
        if (k.way == direct::Way::Direct) return;  // what was still under way
        Rtp r = h;
        if (h.ssrc == k.rtx) {
            if (h.size < 2 || !k.in) return;
            r.seq = be16(payload);
            r.at += 2;
            r.size -= 2;
            payload += 2;
        }
        else {
            Codec c = codec_of_type(h.type);
            if (c == Codec::None || c == Codec::Opus) return;
            if (!k.in || c != k.codec) {
                k.in = std::make_unique<VideoIn>(c);
                k.codec = c;
            }
            reports_[h.ssrc].packet(h, 90000, now_us());
        }
        k.in->packet(r, payload, now_ms());
        frames(user, k);
        return;
    }
}

void Call::frames(const std::string& user, Look& k)
{
    Frame f;
    while (k.in && k.in->next(f, now_ms(), rtt_)) {
        Bytes plain;
        bool ok = dave_ && dave_->decrypt(user, true, f.data.data(), f.data.size(), plain);
        if (!ok && dave_ && !f.other.empty()) ok = dave_->decrypt(user, true, f.other.data(), f.other.size(), plain);
        if (!ok) {
            k.in->need_key();
            continue;
        }
        f.data = std::move(plain);
        f.other.clear();
        if (k.way == direct::Way::Both) {
            // Discord's are here while the direct ones are silent: enough waiting.
            k.way = direct::Way::Discord;
            if (direct_) direct_->let_go(user, true);
        }
        if (k.watcher) k.watcher->frame(k.codec, std::move(f));
        f = {};
    }
}

void Call::rtcp(const uint8_t* p, size_t n)
{
    Feedback f;
    rtcp_parse(p, n, f);
    if (f.sender)
        if (auto it = reports_.find(f.sender); it != reports_.end()) {
            it->second.lsr = f.sender_ntp;
            it->second.lsr_at = now_us();
        }
    uint32_t audio, video;
    {
        std::lock_guard lock(out_.m);
        audio = out_.audio.ssrc;
        video = out_.video.ssrc;
    }
    hiccup_.maybe();
    int64_t now_u = now_us();
    for (auto& b : f.blocks) {
        if (b.ssrc == audio && own_) sound_loss_ = std::clamp(int(b.lost * 100), 3, 30);
        else if (b.ssrc == audio) sound::set_loss(int(b.lost * 100));
        if (b.ssrc == video) cc_.on_loss(b.lost, now_u);
    }
    if (!f.arrivals.empty()) cc_.on_twcc(f.arrivals, now_u);
    if (f.limit > 0) cc_.on_remb(f.limit, now_u);
    if (share_) apply_rate();
    int64_t now = now_ms();
    for (uint32_t k : f.keys) {
        if (k != video || !share_) continue;
        share_->need_key();
        // Who joins asks once or twice. Asking on and on is what somebody does who can make nothing of it, whatever was agreed.
        if (now - refused_since_ > 20000) {
            refused_since_ = now;
            refused_ = 0;
        }
        if (sent_codec_ != Codec::H264 && ++refused_ > 15) {
            say("call %s: somebody cannot read %s, back to H264", id_.c_str(), codec_info(sent_codec_).name);
            share_->codec_refused();
            refused_ = 0;
        }
    }
    size_t again = 0;
    for (auto& [media, seq] : f.nacks) {
        if (media != video || ++again > 250) continue;
        Out::Kept copy;
        {
            std::lock_guard lock(out_.m);
            auto& k = out_.kept[seq % kKept];
            if (k.payload.empty() || k.seq != seq || now - k.again < 20) continue;
            k.again = now;
            copy = k;
        }
        std::lock_guard plock(pacer_m_);
        if (pacer_rtx_.size() < 250) {
            pacer_waiting_ += wire_size(copy.payload);
            pacer_rtx_.push_back({true, std::move(copy), 0, now_u});
            pacer_cv_.notify_one();
        }
    }
}

// ---- packets out

// With out_.m held.
void Call::send_rtp(Out::Stream& s, int type, bool marker, uint16_t seq, uint32_t time, const uint8_t* ext, size_t ext_size,
                    const uint8_t* head, size_t head_size, const uint8_t* p, size_t n)
{
    Bytes b(16 + ext_size + head_size + n);
    b[0] = 0x90;
    b[1] = uint8_t(type | (marker ? 128 : 0));
    put16(&b[2], seq);
    put32(&b[4], time);
    put32(&b[8], &s == &out_.video && is_rtx_type(type) ? s.rtx : s.ssrc);
    put16(&b[12], 0xBEDE);
    put16(&b[14], uint16_t(ext_size / 4));
    memcpy(&b[16], ext, ext_size);
    if (head_size) memcpy(&b[16 + ext_size], head, head_size);
    memcpy(&b[16 + ext_size + head_size], p, n);
    out_.cipher.seal(b, 16);
    send_nowait(out_.udp, b.data(), b.size());
}

void Call::send_audio(const uint8_t* opus, size_t size, uint32_t time, int level, bool plain)
{
    size_t wire = 0;
    {
        std::lock_guard lock(out_.m);
        if (!out_.ready) return;
        Bytes b;
        if (plain) b.assign(opus, opus + size);
        else if (!out_.dave->encrypt(false, out_.audio.ssrc, opus, size, b)) return;
        int flags = own_ ? kSoundshare : kVoice;
        uint8_t ext[4] = {0x10, uint8_t((plain ? 0 : 128) | level), 0x90, uint8_t((flags & 3) << 1 | (flags & 4) >> 2)};
        auto& s = out_.audio;
        send_rtp(s, kOpusType, false, s.seq++, time, ext, 4, nullptr, 0, b.data(), b.size());
        ++s.packets;
        s.bytes += uint32_t(b.size());
        s.last_time = time;
        // The sound of a shared screen is older than this moment by what waited; so picture and sound fit together.
        s.last_at = now_us() - (own_ && !plain ? pulse::desktop_waits_us() : 0);
        wire = 16 + 4 + b.size() + 20 + 28;
    }
    // Voice leaves at once without waiting for the pacer; video yields its budget to audio.
    if (wire && pacer_thread_.joinable()) {
        std::lock_guard plock(pacer_m_);
        pacer_.spend(wire);
    }
}

void Call::voice(const uint8_t* opus, size_t size, uint32_t time, int level)
{
    spoke_at_ = now_ms();
    if (speaking_want_.exchange(1) == 0) {
        if (!own_) emit(Obj().s("on", "talk").s("id", id_).s("user", server_.user).b("is", true).done());
        wake_.ring();
    }
    send_audio(opus, size, time, level, false);
}

void Call::quiet(uint32_t time)
{
    for (int i = 0; i < 5; ++i) send_audio(kSilence, 3, time + uint32_t(i * kFrame), 127, true);
    if (speaking_want_.exchange(0) && !own_)
        emit(Obj().s("on", "talk").s("id", id_).s("user", server_.user).b("is", false).done());
}

// With out_.m held. Returns about how many bytes went onto the line.
size_t Call::send_video_packet(const Out::Kept& k, bool again)
{
    auto& s = out_.video;
    // abs-send-time, transport number, playout delay 0, and which layer it is.
    Bytes ext{0x32, 0, 0, 0, 0x51, 0, 0, 0x62, 0, 0, 0};
    uint32_t send_time = uint32_t(uint64_t(now_us() % 64000000) * 262144 / 1000000);
    ext[1] = uint8_t(send_time >> 16);
    ext[2] = uint8_t(send_time >> 8);
    ext[3] = uint8_t(send_time);
    uint16_t tseq = out_.transport++;
    put16(&ext[5], tseq);
    ext.push_back(uint8_t((again ? 12 : 11) << 4 | (out_.rid.size() - 1)));
    ext.insert(ext.end(), out_.rid.begin(), out_.rid.end());
    while (ext.size() % 4) ext.push_back(0);
    uint8_t number[2];
    put16(number, k.seq);
    auto& c = codec_info(k.codec);
    size_t wire = 16 + ext.size() + (again ? 2 : 0) + k.payload.size() + 20 + 28;
    cc_.on_sent(tseq, now_us(), wire);
    if (again) send_rtp(s, c.rtx, k.marker, s.rtx_seq++, k.time, ext.data(), ext.size(), number, 2, k.payload.data(), k.payload.size());
    else send_rtp(s, c.type, k.marker, k.seq, k.time, ext.data(), ext.size(), nullptr, 0, k.payload.data(), k.payload.size());
    ++s.packets;
    s.bytes += uint32_t(k.payload.size());
    return wire;
}

void Call::send_video(const uint8_t* p, size_t n, bool key, int64_t at)
{
    Codec codec = sent_codec_;
    uint32_t time = uint32_t(at * 9 / 100), ssrc;
    std::shared_ptr<Dave> dave;
    {
        std::lock_guard lock(out_.m);
        if (!out_.ready) return;
        dave = out_.dave;
        ssrc = out_.video.ssrc;
        if (codec != dave_codec_) dave->codec(ssrc, dave_codec_ = codec);
    }
    // Without the lock: a large picture takes a while, and the voice would wait for it.
    Bytes b;
    if (!dave->encrypt(true, ssrc, p, n, b)) return;
    std::vector<Piece> pieces = codec == Codec::AV1 ? packetize_av1(b.data(), b.size(), kPayload, key)
        : codec == Codec::H265 ? packetize_h265(b.data(), b.size(), kPayload) : packetize_h264(b.data(), b.size(), kPayload);
    if (pieces.empty()) return;
    ++pictures_;
    picture_bytes_ += int(n);
    int64_t now = now_us();
    {
        std::lock_guard plock(pacer_m_);
        uint64_t fid = next_frame_id_++;
        for (auto& piece : pieces) {
            pacer_waiting_ += wire_size(piece.data);
            pacer_vid_.push_back({false, {0, time, piece.last, 0, std::move(piece.data), codec, at}, fid, now});
        }
        // The encoder pauses long before this; it comes to it only when the line falls away at once.
        if (Pacer::backlog_ms(pacer_waiting_, target_bps_) > kHopelessMs) {
            bool dropped = false;
            std::erase_if(pacer_vid_, [&](auto& p) {
                if (p.frame_id == fid || p.frame_id == pacer_active_fid_) return false;
                pacer_waiting_ -= wire_size(p.pkt.payload);
                return dropped = true;
            });
            if (dropped) pacer_need_key_ = true;
        }
        crowded_ = Pacer::backlog_ms(pacer_waiting_, target_bps_) > kCrowdedMs;
    }
    pacer_cv_.notify_one();
}

void Call::start_pacer()
{
    if (pacer_thread_.joinable()) return;
    {
        std::lock_guard plock(pacer_m_);
        pacer_stop_ = false;
        pacer_.clear();
    }
    pacer_thread_ = std::thread([this] { pacer_loop(); });
}

void Call::stop_pacer()
{
    {
        std::lock_guard plock(pacer_m_);
        pacer_stop_ = true;
        pacer_rtx_.clear();
        pacer_vid_.clear();
        pacer_waiting_ = 0;
    }
    pacer_cv_.notify_all();
    if (pacer_thread_.joinable()) pacer_thread_.join();
}

void Call::clear_pacer()
{
    std::lock_guard plock(pacer_m_);
    pacer_rtx_.clear();
    pacer_vid_.clear();
    pacer_waiting_ = 0;
    pacer_active_fid_ = 0;
    crowded_ = false;
    pacer_.clear();
}

void Call::pacer_loop()
{
    name_thread("av-pace");
    quick_thread();
    Hiccup hiccup;
    std::unique_lock lock(pacer_m_);
    while (!pacer_stop_) {
        if (pacer_rtx_.empty() && pacer_vid_.empty()) {
            pacer_cv_.wait(lock, [&] { return pacer_stop_ || !pacer_rtx_.empty() || !pacer_vid_.empty(); });
            pacer_.begin(now_us());
            continue;
        }
        lock.unlock();
        hiccup.maybe();
        lock.lock();
        int64_t now = now_us();
        // Packets asked for again are of no use to anybody after so long.
        while (!pacer_rtx_.empty() && now - pacer_rtx_.front().enqueued_us > 300000) {
            pacer_waiting_ -= wire_size(pacer_rtx_.front().pkt.payload);
            pacer_rtx_.pop_front();
        }
        auto& from = pacer_rtx_.empty() ? pacer_vid_ : pacer_rtx_;
        if (from.empty()) continue;
        if (int64_t late = pacer_.tick(now, cc_.pace_bps()); late > 10000) {
            cc_.on_own_delay(now, late);
            ++stalls_;
            stalled_ms_ += int(late / 1000);
        }
        size_t need = wire_size(from.front().pkt.payload);
        if (!pacer_.may(need)) {
            int64_t wait = pacer_.wait_us(need);
            lock.unlock();
            sleep_us(wait);
            lock.lock();
            continue;
        }
        Paced item = std::move(from.front());
        from.pop_front();
        pacer_waiting_ -= need;
        if (!item.again) pacer_active_fid_ = item.pkt.marker ? 0 : item.frame_id;
        crowded_ = Pacer::backlog_ms(pacer_waiting_, target_bps_) > kCrowdedMs;
        lock.unlock();
        size_t wire = 0;
        {
            std::lock_guard out_lock(out_.m);
            if (out_.ready) {
                auto& s = out_.video;
                if (item.again) wire = send_video_packet(item.pkt, true);
                else {
                    item.pkt.seq = s.seq++;
                    auto& kept = out_.kept[item.pkt.seq % kKept];
                    kept = std::move(item.pkt);
                    wire = send_video_packet(kept, false);
                    s.last_time = kept.time;
                    s.last_at = kept.at;
                    s.sent_at = now_us();
                }
            }
        }
        lock.lock();
        pacer_.spend(wire);
    }
}

void Call::set_share_active(bool on)
{
    if (share_counted_ == on) return;
    share_counted_ = on;
    g_active_shares.fetch_add(on ? 1 : -1);
    on ? notes_begin() : notes_end();
}

void Call::apply_rate()
{
    int target = cc_.target_bps();
    target_bps_ = target;
    // The rest is for the headers around the picture.
    if (share_) share_->set_rate(std::max(Congestion::kMinRate, int(target * 0.94 * ask_more_)));
}

// Once a second. An encoder that gets too little of a busy processor makes fewer pictures than it counts
// on, and none of them larger; OpenH264 also gives less than it was asked for after a burst. Then it is asked
// for more, so that the pictures are as fine as the line allows. What is too much waits for the pacer and
// never reaches the line.
void Call::look_at_encoder(int64_t now)
{
    double secs = double(now - looked_at_) / 1000;
    looked_at_ = now;
    int pictures = pictures_.exchange(0), stalls = stalls_.exchange(0), stalled = stalled_ms_.exchange(0);
    double gave = picture_bytes_.exchange(0) * 8 / secs, may = cc_.target_bps() * 0.94;
    (++line_looks_ % 10 ? say : note)("line: %d of at most %d kbit, %.0f ms wait in it, %d pictures of %.0f kbit, asked for %.2f times%s, %d stalls of %d ms",
        cc_.target_bps() / 1000, cc_.ceiling_bps() / 1000, cc_.queue_ms(), pictures, gave / 1000, ask_more_, was_crowded_.exchange(false) ? ", crowded" : "", stalls, stalled);
    if (secs > 2 || pictures < 5) ask_more_ = 1;
    else {
        // All pictures made and still less: there is not more to show.
        double most = pictures > share_->plan().fps * secs * 0.8 ? 1.0 : 1.5;
        double part = gave / may;  // there is room for all but the headers, which is about 0.95
        ask_more_ = std::clamp(ask_more_ * (part < 0.85 ? 1.15 : part > 1 ? 0.8 : part > 0.92 ? 0.92 : 1), 0.7, most);
    }
    apply_rate();
}

void Call::send_rtcp(Bytes b)
{
    std::lock_guard lock(out_.m);
    if (!out_.ready) return;
    out_.cipher.seal(b, 8);
    send_nowait(out_.udp, b.data(), b.size());
}

// ---- sharing

void Call::sharing(const std::string& what, bool on, const std::string& why)
{
    emit(Obj().s("on", "sharing").s("id", id_).s("what", what).b("is", on).s("why", why).done());
}

void Call::share(Share::Plan plan, bool on)
{
    if (!on) {
        if (!share_ || share_->plan().what != plan.what) return;
        std::string what = share_->plan().what;
        stop_desktop_sound();
        share_.reset();
        set_share_active(false);
        clear_pacer();
        announce_video();
        sharing(what, false);
        return;
    }
    if (share_ && share_->plan().what == "screen" && plan.what == "screen") {
        // At once, and also when nobody looks or the new source cannot be opened.
        if (!plan.sound) stop_desktop_sound();
        share_->change(std::move(plan));
        return;
    }
    if (share_) share({share_->plan().what, "", "", 0, 0, 0, false}, false);
    auto number = ++share_number_;
    std::string what = plan.what;
    int most_w = plan.w > 0 ? plan.w : 3840, most_h = plan.h > 0 ? plan.h : 2160;
    cc_.reset(share_natural_rate(most_w, most_h, plan.fps));
    voice_late_ = g_voice_late.load();
    ask_more_ = 1;
    clear_pacer();
    start_pacer();
    sent_codec_ = Codec::H264;
    set_share_active(true);
    feed_.reset();
    if (stream_ && what == "screen") {
        plan.to = feed_ = std::make_shared<Feed>();
        // Who watches directly may get more pictures a second than Discord allows this account.
        overlan::Snapshot snap;
        uint64_t generation;
        overlan::watch().latest(snap, generation);
        if (snap.usable()) plan.source_fps = 60;
    }
    share_ = std::make_unique<Share>(plan,
        [this](const uint8_t* p, size_t n, bool key, int64_t at) { send_video(p, n, key, at); },
        [this, what, number] {
            post([this, what, number] {
                if (number != share_number_ || !share_) return;
                sharing(what, true);
                if (share_->plan().sound) start_desktop_sound(share_->plan().source);
            });
        },
        [this, what, number](std::string why) {
            post([this, what, number, why] {
                if (number != share_number_ || !share_) return;
                stop_desktop_sound();
                share_.reset();
                set_share_active(false);
                clear_pacer();
                announce_video();
                sharing(what, false, why);
            });
        },
        [this, what, number](std::string why) {
            post([this, what, number, why] {
                if (number != share_number_ || !share_) return;
                if (why.empty()) {
                    if (step_ == Step::Up) announce_video();
                    sharing(what, true);
                    if (share_->plan().sound) start_desktop_sound(share_->plan().source);
                }
                else sharing(what, true, why);
            });
        },
        [this] {
            if (crowded_) was_crowded_ = true;
            return !crowded_;
        },
        [this](Codec c) { sent_codec_ = c; });
    if (own_) {
        card_codecs_look();
        share_->set_codec(agreed_);
    }
    apply_rate();
    if (mirror_w_ > 0) share_->mirror(true, "call:" + id_ + ":" + server_.user, mirror_w_, mirror_h_);
    if (step_ == Step::Up) announce_video();
}

// The desktop's sound beside a shared screen: 20 ms at a time by our own clock. A live share whose
// source changed only tells the sound where to take it from.
void Call::start_desktop_sound(const std::string& source)
{
    if (!pulse::open_desktop({source, sound::output_device()})) return;
    if (sound_thread_.joinable()) return;
    sound_stop_ = false;
    sound_thread_ = std::thread([this] {
        name_thread("av-desktop");
        quick_thread();
        int err;
        auto enc = opus_encoder_create(kRate, 2, OPUS_APPLICATION_AUDIO, &err);
        opus_encoder_ctl(enc, OPUS_SET_BITRATE(128000));
        opus_encoder_ctl(enc, OPUS_SET_COMPLEXITY(10));
        opus_encoder_ctl(enc, OPUS_SET_INBAND_FEC(2));  // 2: not where it would harm music
        int loss = 0;
        // For those who watch directly: as good as it gets, for there is room beside the pictures.
        OpusEncoder* fine = nullptr;
        int fine_bps = 0;
        auto finely = [&](const float* pcm, int64_t at) {
            int bps = direct_ ? direct_->sound_bps() : 0;
            if (!bps) return;
            if (!fine) {
                fine = opus_encoder_create(kRate, 2, OPUS_APPLICATION_AUDIO, &err);
                if (!fine) return;
                opus_encoder_ctl(fine, OPUS_SET_COMPLEXITY(10));
                opus_encoder_ctl(fine, OPUS_SET_VBR_CONSTRAINT(1));
                fine_bps = 0;
            }
            if (fine_bps != bps) opus_encoder_ctl(fine, OPUS_SET_BITRATE(fine_bps = bps));
            uint8_t b[direct::kMostSound];
            int n = pcm ? opus_encode_float(fine, pcm, kFrame, b, sizeof b) : 3;
            if (!pcm) memcpy(b, kSilence, 3);
            if (n > 0) direct_->sound(b, size_t(n), at);
        };
        uint32_t time = 0;
        // A test cannot wait the minutes that two clocks take to come apart: how much ours goes wrong, in millionths.
        const char* wrong = testing() ? getenv("KREW_AV_TEST_CLOCK") : nullptr;
        const int64_t step = 20000 + (wrong ? std::clamp(atoi(wrong), -5000, 5000) / 50 : 0);
        int empty = 1000;
        int64_t next = now_us();
        // Where we are in what the call plays: a little behind, as it comes by another clock and in pieces.
        int64_t heard = -1;
        std::vector<float> voices(2 * kFrame);
        g_voices_wanted = true;
        while (!sound_stop_) {
            float pcm[2 * kFrame];
            int64_t upto = sound::played() - kFrame;
            if (heard < 0 || heard > upto || heard < upto - 3 * kFrame) heard = upto - kFrame;
            {
                std::lock_guard lock(g_voices_m);
                g_voices.get(std::max<int64_t>(heard, 0), voices.data(), kFrame);
            }
            heard += kFrame;
            pulse::read_desktop(pcm, kFrame, voices);
            float peak = 0;
            for (float v : pcm) peak = std::max(peak, std::abs(v));
            empty = peak > 0.00003f ? 0 : empty + 1;
            if (empty < 25) {
                if (int l = sound_loss_; l != loss) opus_encoder_ctl(enc, OPUS_SET_PACKET_LOSS_PERC(loss = l));
                uint8_t b[1275];
                int n = opus_encode_float(enc, pcm, kFrame, b, sizeof b);
                if (n > 0) voice(b, size_t(n), time, 20);
                finely(pcm, next - 20000);
            }
            else if (empty == 25) {
                quiet(time);
                finely(nullptr, next - 20000);
            }
            time += kFrame;
            next += step;
            int64_t wait = next - now_us();
            if (wait > 0) sleep_us(wait);
            else if (wait < -200000) next = now_us();
        }
        opus_encoder_destroy(enc);
        if (fine) opus_encoder_destroy(fine);
        g_voices_wanted = false;
        pulse::close_desktop();
    });
}

void Call::stop_desktop_sound()
{
    sound_stop_ = true;
    if (sound_thread_.joinable()) sound_thread_.join();
}

// ---- what is due

void Call::timers()
{
    int64_t now = now_ms();
    bool line = ws_ && !ws_->code() && ws_->fd() != kNoSocket;
    if (std::exchange(step_told_, step_) != step_) say("call %s: step %d", id_.c_str(), int(step_));
    if (line && dave_) dave_->tick();
    if (line) {
        if (step_ != Step::Up && now - step_at_ > 12000) {
            say("call %s: the server stopped answering at step %d", id_.c_str(), int(step_));
            if (step_ == Step::Discover) text(32, "{}");
            ws_->close(4000);
            return;
        }
        if (beat_every_ && now >= beat_at_) {
            if (now - beat_seen_ > beat_every_ + 10000) {
                ws_->close(4000);
                return;
            }
            text(3, Obj().i("t", unix_us() / 1000).i("seq_ack", seq_ack_).done());
            beat_at_ = now + beat_every_;
        }
        if (step_ == Step::Discover && now >= discover_at_) {
            uint8_t b[74] = {};
            put16(b, 1);
            put16(b + 2, 70);
            put32(b + 4, out_.audio.ssrc);
            send_nowait(udp_, b, sizeof b);
            discover_at_ = now + 400;
        }
        if (step_ == Step::Up) {
            int want = speaking_want_ ? (own_ ? kSoundshare : kVoice) : 0;
            // Off is said a good while late, so that pauses between words do not become messages.
            if (want != speaking_said_ && (want || now - spoke_at_ > 2000)) {
                text(5, Obj().i("speaking", want).i("delay", 0).i("ssrc", out_.audio.ssrc).done());
                speaking_said_ = want;
            }
            if (std::exchange(wants_dirty_, false)) send_wants();
            if (own_ && !codecs_told_ && !card_codecs().empty()) text(14, Obj().raw("codecs", codec_list()).done());
        }
    }
    if (udp_ == kNoSocket || !out_.ready) return;
    if (share_) {
        if (now - looked_at_ >= 1000) look_at_encoder(now);
        // Asked for again until it is granted: whoever watches sees no gap when a picture was dropped before it had a number.
        if (now - last_pacer_key_ >= 1500 && pacer_need_key_.exchange(false)) {
            last_pacer_key_ = now;
            share_->need_key();
        }
        if (uint64_t n = g_voice_late.load(); n != voice_late_) {
            voice_late_ = n;
            say("line: the voice comes late");
            cc_.on_voice_late(now_us());
            if (direct_) direct_->voice_late();
            apply_rate();
        }
    }
    int ping_every = !stream_ && g_active_shares.load() > 0 ? 250 : 5000;
    if (now >= ping_at_) {
        uint8_t b[8];
        put32(b, 0x1337CAFE);
        put32(b + 4, ++ping_number_);
        pings_[ping_number_ % pings_.size()] = now_us();
        send_nowait(udp_, b, sizeof b);
        ping_at_ = now + ping_every;
    }
    else if (ping_at_ - now > ping_every) {
        ping_at_ = now + ping_every;
    }
    if (!early_.empty()) {
        std::deque<Early> held;
        held.swap(early_);
        for (auto& e : held) {
            Rtp h;
            if (now_us() - e.at < 2000000 && rtp_parse(e.packet.data(), e.packet.size(), h)) {
                if (audio_of_.contains(h.ssrc)) rtp(e.packet.data(), e.packet.size(), h);
                else early_.push_back(std::move(e));
            }
        }
    }
    for (auto& [user, u] : users_)
        if (u.talking && now - u.heard > 350) talking(user, false);
    if (stream_ && !own_)
        if (std::string who = voices_->look_for_doubles(); !who.empty())
            emit(Obj().s("on", "echo").s("id", id_).s("user", who).done());
    uint32_t self = out_.audio.ssrc;
    for (auto& [user, k] : looks_) {
        if (k.way == direct::Way::Direct && direct_ && k.bad->exchange(false)) direct_->need_key(user);
        if (!k.ssrc || k.way == direct::Way::Direct || k.resting()) continue;
        if (k.in) {
            if (k.bad->exchange(false)) k.in->need_key();
            frames(user, k);
            if (auto m = k.in->missing(now, rtt_); !m.empty()) send_rtcp(rtcp_nack(self, k.ssrc, m));
        }
        bool wants = !k.in || k.in->take_wants_key() || k.in->waiting();
        if (!wants) k.asks = 0;
        // In a stream in which nothing moves all hangs on one key picture, and the first is easily lost: it may even
        // come before the key to read it. So it is asked for again soon, and more and more seldom while none comes.
        static constexpr int64_t kPauses[] = {0, 200, 300, 450, 700, 1000, 1000, 1000, 1000, 1000};
        if (wants && now - k.asked >= (k.asks < 10 ? kPauses[k.asks] : 2000)) {
            ++k.asks;
            k.asked = now;
            send_rtcp(rtcp_pli(self, k.ssrc));
        }
    }
    if (arrivals_.any() && now >= arrivals_at_) {
        arrivals_at_ = now + 100;
        send_rtcp(arrivals_.report(self, arrivals_media_));
    }
    if (now >= report_at_) {
        bool video = false;
        std::vector<Report*> all;
        for (auto& [ssrc, r] : reports_)
            if (r.last >= 0 && r.got > r.got_before) {
                all.push_back(&r);
                video |= !audio_of_.contains(ssrc);
            }
        if (!all.empty()) send_rtcp(rtcp_receiver(self, all, now_us()));
        report_at_ = now + (video ? 1000 : 5000);
    }
    if (now >= sender_at_) {
        sender_at_ = now + 5000;
        for (auto s : {&out_.audio, &out_.video}) {
            Bytes b;
            {
                std::lock_guard lock(out_.m);
                int64_t ago = now_us() - s->last_at;
                if (!s->packets || now_us() - std::max(s->last_at, s->sent_at) > 6000000) continue;
                int rate = s == &out_.audio ? kRate : 90000;
                b = rtcp_sender(s->ssrc, ntp_now(), s->last_time + uint32_t(ago * rate / 1000000), s->packets, s->bytes);
            }
            send_rtcp(std::move(b));
        }
    }
}

// Only the main thread touches these.
std::map<std::string, std::shared_ptr<Call>> all, leaving;

std::shared_ptr<Call> find(const std::string& id)
{
    std::erase_if(all, [](auto& c) { return c.second->ended(); });
    auto it = all.find(id);
    return it == all.end() ? nullptr : it->second;
}

} // namespace

namespace calls {

void join(const Json& c)
{
    std::string id = c.str("id");
    Server s{c.str("endpoint"), c.str("server"), c.str("channel"), c.str("user"), c.str("session"), c.str("token"),
             strtoull(c.str("group", c.str("channel")).c_str(), nullptr, 10), c.integer("rate", 64000, 8000, 384000), c.integer("turn", 0, 0, 1 << 30)};
    if (id.empty() || s.endpoint.empty() || s.user.empty()) return;
    if (c.has("direct_known")) direct::seed_known(c["direct_known"]);
    if (auto old = find(id)) return old->move(std::move(s));
    auto call = std::make_shared<Call>(id, c.str("kind") == "stream", c.flag("own"), std::move(s));
    all[id] = call;
    std::erase_if(leaving, [](auto& c) { return c.second->ended(); });
    auto before = leaving.find(id);
    call->start(before == leaving.end() ? nullptr : before->second);
}

void hang(const std::string& id)
{
    if (auto c = find(id)) {
        c->hang();
        leaving[id] = c;
        all.erase(id);
    }
}

void look(const Json& c)
{
    if (auto call = find(c.str("id")))
        call->post([call = call.get(), user = c.str("user"), on = c.flag("on"), w = c.integer("w", 0, 0, 16384), h = c.integer("h", 0, 0, 16384), rest = c.flag("rest")] {
            call->look(user, on, w, h, rest);
        });
}

void share(const Json& c, bool screen)
{
    auto call = find(c.str("id"));
    if (!call) return;
    std::string source = screen ? c.str("source") : "";
    int w = c.integer("w", 1280, 0, 16384), h = c.integer("h", 720, 0, 16384);
    if (screen && w <= 0) {
        int sw = 0, sh = 0;
        if (screen_size(source, sw, sh)) {
            w = std::clamp(sw, 2, 3840) / 2 * 2;
            h = std::clamp(sh, 2, 2160) / 2 * 2;
        }
        else {
            w = h = 0;
        }
    }
    Share::Plan p{screen ? "screen" : "camera", c.str("device"), source, w, h, c.integer("fps", 30, 1, 60), screen && c.flag("sound"), screen && c.flag("clear")};
    call->post([call = call.get(), p, on = c.flag("on")] { call->share(p, on); });
}

void leave_all()
{
    std::vector<std::shared_ptr<Call>> left;
    for (auto& [id, c] : all) {
        c->hang();
        left.push_back(c);
    }
    for (auto& [id, c] : leaving) left.push_back(c);
    int64_t until = now_ms() + 1500;
    for (auto& c : left)
        while (!c->ended() && now_ms() < until) sleep_us(5000);
}

} // namespace calls
