// A screen shared straight from Krew to Krew over Overlan, beside Discord's stream. One of these
// belongs to a stream call: the one who shares sends, the ones who watch receive. Discord's stream
// is always there; this one is an extra for each viewer by themselves, and gives way as soon as it
// is not the better of the two.
#pragma once
#include <array>
#include <atomic>
#include <cstdint>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include <vector>

#include "direct_line.hpp"
#include "overlan.hpp"
#include "util.hpp"

struct Json;
class Feed;
class Share;

namespace direct {

// The UDP port on our Overlan address is one of these. Not a fixed one: for a program that takes a port
// of its own choice Windows' firewall asks "Do you want to allow ... networks to access this app?", in
// the middle of the call, whatever rule there is for the network. For a port that Windows gives it never
// asks. So ports are taken from Windows until it gives one of these, and who looks for us tries them all.
constexpr int kPorts = 16;
constexpr int port_at(int i) { return 49800 + 1024 * i; }
constexpr bool is_our_port(int port) { return port >= port_at(0) && port <= port_at(kPorts - 1) && (port - port_at(0)) % 1024 == 0; }

// What the call tells its direct side, a few times a second.
struct View {
    bool up = false;                            // the call is up and its end-to-end key stands
    std::string scope;                          // which call it is: channel and stream server
    std::vector<std::array<uint8_t, 32>> keys;  // the DAVE epoch authenticator, once there is one
    std::set<std::string> users;                // who else Discord says is in the call
    std::shared_ptr<Feed> feed;                 // the pictures of our own screen while we share it
    bool sound = false;                         // and its sound goes with them
    std::set<std::string> looks;                // whose screen is on ours
};

// How somebody's pictures reach us. Both: directly, but it has gone quiet, so Discord's are asked for too.
enum class Way { Discord, Both, Direct };

// What the direct side tells the call, on the direct side's thread.
struct Sink {
    std::function<void(const std::string& user, Way way)> way;
    std::function<void(const std::string& user, Codec codec, Frame frame)> frame;
    // Whether this user's sound comes along, and each packet of it when it is to be played.
    std::function<void(const std::string& user, bool on)> loud;
    std::function<void(const std::string& user, uint16_t number, uint32_t time, Bytes opus)> sound;
};

class Direct : public std::enable_shared_from_this<Direct> {
  public:
    using Send = std::function<bool(const std::string&, int, const void*, size_t)>;

    Direct(std::string call, bool own, std::string user, Sink sink);
    ~Direct();
    // Between these two it says hello to the members of the network, and hears theirs.
    void start();
    void stop();
    void set(View v);
    // The call shows this user's direct pictures no longer: Discord's were there again while ours were
    // silent (a fault of the way), or what they came for has ended.
    void let_go(const std::string& user, bool fault);
    // The decoder could not go on with what came directly.
    void need_key(const std::string& user);
    void voice_late();
    // The sound of our screen, 20 ms at a time, for those who watch directly: bits a second for its
    // encoder, 0 while there is nobody. `at_us` is when it began.
    int sound_bps() const { return sound_bps_; }
    void sound(const uint8_t* opus, size_t size, int64_t at_us);

    // On the engine's thread. tick() says how long it can wait in microseconds, or -1 once it is over.
    void packet(const uint8_t* p, size_t n, const std::string& ip, int port, const overlan::Snapshot& snap, int64_t now_us, const Send& send);
    int64_t tick(int64_t now_us, const overlan::Snapshot& snap, const Send& send);

  private:
    struct Key {
        std::array<uint8_t, 32> auth;
        int64_t until;  // milliseconds; 0 while it is the newest
    };
    struct Peer {
        uint32_t member = 0;
        std::string name, address, user;
        int port = 0;
        uint8_t codecs = 0;
        bool sharing = false, ok = false, refused = false;
        int64_t heard_at = 0;
    };
    struct Viewer {
        explicit Viewer(int ceiling) : out(ceiling) {}
        uint32_t member = 0;
        std::string address, user;
        int port = 0;
        std::array<uint8_t, 32> theirs{}, ours{};  // the public halves of the handshake
        std::unique_ptr<Session> session;
        Outlet out;
        uint8_t codecs = 1;  // what they decode
        bool wants = false;
        int stage = 0;  // which of the two encoders
        int64_t heard_at = 0, wants_at = 0, thin_at = 0, other_at = 0, back_after = 20000000;
    };
    enum class Step { Resting, Joining, Trying, On };
    struct Watching {
        Step step = Step::Resting;
        Way way = Way::Discord;
        uint32_t member = 0, tag = 0;
        std::string address;
        int port = 0;
        std::array<uint8_t, 32> secret{}, ours{};
        std::unique_ptr<Session> session;
        std::unique_ptr<Inlet> in;
        Gauge gauge;
        Arrivals arrivals;
        bool wants = false, ready = false, fallen = false, over = false, fault = false, loud = false;
        int rtt = 80;
        double loss = 0;
        int w = 0, h = 0, fps = 0, kbit = 0;
        bool full = true;
        int64_t since = 0, joined_at = 0, heard_at = 0, rest_until = 0, wants_at = 0;
        int64_t ping_at = 0, arrivals_at = 0, ask_at = 0, calm_at = 0;
        int freezes = 0;
        std::deque<std::pair<int64_t, int64_t>> frozen;  // when, and the sum of it by then
        std::deque<int64_t> changes;
        std::string why;
    };

    Bytes greet(uint8_t type, const uint8_t* body, size_t size) const;
    bool ungreet(const uint8_t* p, size_t n, uint8_t* body, size_t size) const;
    Bytes hello(uint32_t from, uint32_t to) const;
    Bytes handshake(uint8_t type, uint32_t from, uint32_t to, uint32_t tag, const std::array<uint8_t, 32>& half) const;
    void on_hello(const uint8_t* p, size_t n, const overlan::Member& from, int port, const overlan::Snapshot& snap, const Send& send);
    void on_join(const uint8_t* p, size_t n, const overlan::Member& from, int port, const overlan::Snapshot& snap, const Send& send);
    void on_accept(const uint8_t* p, size_t n, const overlan::Member& from, const overlan::Snapshot& snap);
    void from_viewer(Viewer& v, const Bytes& b, const Send& send);
    void from_sharer(const std::string& user, Watching& w, const Bytes& b, uint64_t number);
    size_t say_to(Viewer& v, const Bytes& plain, const Send& send);
    void say_to(Watching& w, const Bytes& plain, const Send& send);

    // One encoder and everybody it is for. The second is for those with a much worse line, so that
    // they do not make the picture worse for the others.
    struct Stage {
        std::unique_ptr<Share> share;  // only the engine's thread touches it
        std::shared_ptr<Feed> feed;    // what it was made for
        std::atomic<int> rate{0}, waits{0};      // bits a second; and how long the longest queue behind it is, in ms
        std::atomic<Codec> codec{Codec::H264};   // of the pictures that come out
        Codec asked = Codec::H264;
        int refused = 0;                         // times somebody asked for a key picture lately
        int64_t refused_at = 0;
        int64_t since = 0, idle_at = 0, low_at = 0, high_at = 0, noted_at = 0;
        std::atomic<int> size{0};  // which of the sizes
        std::mutex m;
        std::deque<std::shared_ptr<const Picture>> fresh;
    };
    void encoded(Stage& s, const uint8_t* data, size_t size, bool key, int64_t at_us);
    void sort_viewers(const overlan::Snapshot& snap, const Send& send);
    int64_t play(int which, const Send& send);
    int64_t serve(const overlan::Snapshot& snap, const Send& send);
    void size_up(Stage& s, int bps, bool full);
    int64_t watch(const std::string& user, Watching& w, const overlan::Snapshot& snap, const Send& send);
    void fall(const std::string& user, Watching& w, const char* why, bool fault, int64_t rest_ms, const Send& send);
    void go(const std::string& user, Watching& w, Way way);
    void tell(const overlan::Snapshot& snap);

    const std::string call_;
    const bool own_;
    const std::string user_;
    Sink sink_;

    std::mutex m_;
    View view_;
    int64_t now_ = 0;        // of this turn, microseconds
    std::vector<Key> keys_;  // newest first; the one before for a few seconds more
    std::map<uint32_t, Peer> peers_;
    std::map<uint32_t, int> greeted_;  // how often members were greeted who have not answered
    int64_t next_hello_ = 0, told_at_ = 0;
    std::string told_;
    bool closing_ = false;

    // Sending: one paced line for each viewer.
    std::map<uint32_t, std::unique_ptr<Viewer>> viewers_;
    Stage stages_[2];
    int64_t refused_at_ = 0;
    std::atomic<int> sound_bps_{0};
    std::mutex sounds_m_;
    std::deque<std::pair<int64_t, Bytes>> sounds_;

    // Receiving, by Discord user.
    std::map<std::string, Watching> watching_;
};

// The parent's answers about who is who, remembered for this helper: (Overlan member, Discord id).
// `direct_known` in a call carries what the program remembered from before.
void seed_known(const Json& list);
void confirm(uint32_t member, const std::string& user, bool ok);
// The most that sharing directly may send in all, in bits a second (0: what the line has), and whether
// Overlan's server, which somebody pays for, may carry as much as a line between two members;
// and how good the sound is.
void limits(int most_bps, bool relay_freely, int sound_bps);

// Leaves every direct stream and stops the network thread.
void shutdown();

} // namespace direct
