// How pictures cross a line between two Krews: cut into pieces with parity, sent evenly, asked for
// again when lost, and held back a moment so that there is time for that. No sockets and no clocks in
// here, only bytes and the time one is told. What comes in is genuine (it was sealed for us), yet it
// is read as if it were not.
#pragma once
#include <array>
#include <cstdint>
#include <deque>
#include <map>
#include <memory>
#include <vector>

#include "congestion.hpp"
#include "rtp.hpp"

namespace direct {

// The largest UDP payload. Overlan carries IP packets of up to 1380 bytes, and of 1232 where a path
// allows no more; 1200 and the 28 bytes of IP and UDP fit both, so nothing is ever cut in two.
constexpr size_t kMtu = 1200;
constexpr size_t kSealed = 16 + 16;                  // head and tag of a sealed packet
constexpr size_t kPieceHead = 20;
constexpr size_t kPiece = kMtu - kSealed - kPieceHead;
constexpr size_t kMostPicture = 4 << 20;
constexpr size_t kSoundHead = 7;
constexpr size_t kMostSound = kMtu - kSealed - kSoundHead;  // of one Opus packet

// What a sealed packet says, by its first byte.
enum Say : uint8_t { kPicture = 1, kArrivals = 2, kAgain = 3, kKey = 4, kPing = 5, kPong = 6, kBye = 7, kSound = 8, kSoundAgain = 9 };

constexpr uint8_t kSealedType = 4;  // a packet's type, beside the hello and the two of the handshake

// Two ends that share keys: seals packets, and opens each once.
class Session {
  public:
    Session(uint32_t tag, const uint8_t send[32], const uint8_t receive[32]);
    ~Session();
    Session(const Session&) = delete;
    uint32_t tag() const { return tag_; }
    Bytes seal(const Bytes& plain, uint16_t& number);  // `number` is what the arrivals are told by
    bool open(const uint8_t* p, size_t n, Bytes& plain, uint64_t& number);

  private:
    uint32_t tag_;
    uint8_t send_[32], receive_[32];
    uint64_t next_ = 1, newest_ = 0;
    std::array<uint64_t, 64> seen_{};  // which of the last 4096 numbers came
};

// One encoded picture, the same for everybody who watches.
struct Picture {
    int64_t at_us = 0;
    Codec codec = Codec::H264;
    bool key = false;
    Bytes data;
};

// The sending end of one viewer.
class Outlet {
  public:
    explicit Outlet(int ceiling);
    void set_ceiling(int bps);
    void picture(std::shared_ptr<const Picture> p, int64_t now_us);
    // The sound beside the pictures goes before them; numbered by us, `at_us` as with a picture.
    void sound(const Bytes& opus, int64_t at_us, int64_t now_us);
    void sound_again(const uint8_t* p, size_t n);
    // The next packet that may go now; false when there is none or it is too soon.
    bool take(Bytes& plain, int64_t now_us);
    void sent(uint16_t number, size_t payload, int64_t now_us);
    int64_t wait_us();                                   // until take() may have something again
    void arrivals(const uint8_t* p, size_t n, int64_t now_us);
    void again(const uint8_t* p, size_t n, int64_t now_us);
    void line(int rtt_ms, double loss, int64_t now_us);  // as the viewer measured it, a few times a second
    void voice_late(int64_t now_us) { cc_.on_voice_late(now_us); }
    void key_wanted(bool waiting, int64_t now_us);  // `waiting`: nothing else is of use to the viewer
    bool take_wants_key() { return std::exchange(wants_key_, false); }

    // Its pictures come from another encoder now: only a key picture of that one goes on.
    void new_source();
    int encoder_bps() const;  // what is left for the pictures themselves
    int target_bps() const { return cc_.target_bps(); }
    // Nearly all goes out that may: then the line is what holds the pictures back. Otherwise there is not more to show, or
    // nobody asked for more yet, and a small number says nothing of the line.
    bool full() const { return gone_bps_ > cc_.target_bps() * 0.75; }
    int rtt_ms() const { return rtt_ms_; }
    double loss() const { return loss_slow_; }
    int queue_ms() const;
    uint64_t sent_again() const { return sent_again_; }

  private:
    struct Kept {
        std::shared_ptr<const Picture> p;
        int parity = 0;
        std::map<uint16_t, int64_t> again;  // when each piece was last sent again
    };
    struct Item {
        std::shared_ptr<const Picture> p;
        uint32_t number = 0;
        uint16_t index = 0;
        uint8_t parity = 0;
        bool again = false;
    };
    double share_parity() const;
    static Bytes write(const Item& i);

    struct Sounding {
        uint16_t number = 0;
        Bytes packet;
    };
    Congestion cc_;
    std::deque<Sounding> sounds_;  // the last two seconds
    std::deque<Bytes> urgent_;
    uint16_t sound_number_ = 0;
    int64_t sound_at_ = 0;
    uint32_t number_ = 0;  // of the pictures this viewer was sent, so that none seems to be missing that never went
    std::map<uint32_t, Kept> kept_;
    std::deque<Item> queue_, again_;
    size_t queued_ = 0;
    Pacer pacer_;
    bool sending_ = false;  // something waits; after a pause the pacer begins anew
    int64_t taken_at_ = 0, key_at_ = 0;
    double gone_ = 0, gone_bps_ = 0;  // bytes in this half second, and the rate of the last
    int64_t gone_since_ = 0;
    bool starved_ = true, wants_key_ = true;  // nothing is of use before a key picture
    int rtt_ms_ = 80;
    double loss_slow_ = 0;
    std::deque<double> losses_;  // of the last twenty seconds: what this line always loses
    uint64_t sent_again_ = 0;
};

// How much of what was sent did not come, over the last second.
class Gauge {
  public:
    void packet(uint64_t number);
    double tick();  // five times a second

  private:
    uint64_t newest_ = 0, before_ = 0, got_ = 0;
    std::deque<std::pair<uint64_t, uint64_t>> last_;  // sent and got, for each fifth of a second
};

// The receiving end.
class Inlet {
  public:
    void piece(const uint8_t* p, size_t n, int64_t now_us);
    void sound(const uint8_t* p, size_t n, int64_t now_us);
    struct Sound {
        uint16_t number = 0;
        int64_t at_us = 0;
        Bytes opus;
    };
    // The next sound whose time has come, early by what it takes to be heard.
    bool next_sound(Sound& out, int64_t now_us);
    std::vector<uint16_t> missing_sounds(int64_t now_us);
    // The next whole picture whose time has come.
    bool next(Frame& out, Codec& codec, int64_t now_us);
    // Pieces to ask for again: picture and piece, or 0xFFFF for all of a picture nothing came of.
    std::vector<std::pair<uint32_t, uint16_t>> missing(int64_t now_us);
    bool take_wants_key(int64_t now_us);
    void need_key() { waiting_ = wants_key_ = true; }
    void line(int rtt_ms, double loss);

    struct Told {
        uint64_t pictures = 0, bytes = 0, repaired = 0, asked = 0, given_up = 0;
        int freezes = 0;
        int64_t frozen_ms = 0;
        int64_t delay_us = 0;  // of the last picture, by the sender's clock and ours; for tests on one machine
    };
    const Told& told() const { return told_; }
    int hold_ms() const { return int(hold_us_ / 1000); }
    bool waiting() const { return waiting_; }

  private:
    struct Coming {
        int64_t at_us = 0;  // the sender's clock
        uint32_t size = 0;  // 0: only known to be missing
        uint16_t pieces = 0, got = 0;
        uint8_t parity = 0;
        bool key = false;
        Codec codec = Codec::None;
        Bytes data;
        std::vector<uint8_t> have;
        std::map<uint16_t, Bytes> spare;
        int64_t last_us = 0, whole_us = 0;
        struct Asked {
            int64_t at = 0;
            int tries = 0;
        };
        std::map<uint16_t, Asked> asked;
        bool whole() const { return size && got == pieces; }
    };
    static size_t length(const Coming& c, size_t index);
    void repair(Coming& c, uint16_t group, int64_t now_us);
    int64_t due(const Coming& c) const { return c.at_us + offset() + hold_us_; }
    int64_t offset() const { return std::min(least_[0], least_[1]); }
    void deliver(Frame& out, Codec& codec, int64_t now_us);  // the first of them
    void drop_before(uint32_t number);
    void restart();

    void measure(int64_t at_us, int64_t now_us);

    static constexpr int64_t kFar = int64_t(1) << 60;
    std::map<int64_t, Sound> sounds_;  // by their number followed across its wrap
    std::map<int64_t, Coming::Asked> no_sound_;
    int64_t next_sound_ = -1, last_sound_ = -1;
    std::map<uint32_t, Coming> coming_;
    size_t room_ = 0;
    uint32_t next_ = 0, last_ = 0;
    bool any_ = false, waiting_ = true, wants_key_ = true;
    int64_t key_asked_ = 0;
    int64_t least_[2] = {kFar, kFar}, least_from_ = 0;  // the quickest way across, of the last ten seconds
    int64_t hold_us_ = 200000, need_us_ = 0;
    int64_t sound_wait_us_ = 0, sound_moved_us_ = 0;  // from when a sound was made, by their clock, to when it is handed on, by ours
    int rtt_ms_ = 80;
    double loss_ = 0;
    int64_t shown_us_ = 0, shown_at_ = 0;
    uint32_t shown_ = 0;
    Told told_;
};

} // namespace direct
