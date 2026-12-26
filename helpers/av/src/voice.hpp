// One person's voice: packets in from the network in any order, even sound out.
#pragma once
#include <map>
#include <mutex>

#include <opus/opus.h>

#include "slew.hpp"
#include "util.hpp"

class Voice {
  public:
    // `stream`: the sound of what somebody shows, which may be music.
    explicit Voice(bool stream = false);
    ~Voice();
    Voice(const Voice&) = delete;
    void packet(uint16_t seq, uint32_t time, const uint8_t* opus, size_t size, int64_t now_us);
    // Adds the next `frames` stereo frames. Costs next to nothing while the person is silent.
    // `even`: their voice is brought to the loudness of the others first.
    // `energy`, if given, gets the sum of squares of what was taken before `gain`.
    void mix(float* out, int frames, float gain, double* energy = nullptr, bool even = false);

    double held_ms();  // how much waits now, for tests
    // Packets of which nothing came and that were made up, or got back from the one after; swings put in or left
    // out, or packets of a stream played slower or faster; packets thrown away.
    struct Counts {
        int made_up = 0, repaired = 0, stretched = 0, dropped = 0;
    };
    Counts counts();

  private:
    void decode_next();
    void keep_up();
    void even_out();
    bool stretch(bool shorter);
    struct Packet {
        uint32_t time;
        Bytes data;
    };
    std::mutex m_;
    OpusDecoder* opus_;
    std::map<int64_t, Packet> waiting_;
    std::vector<float> pcm_;
    size_t at_ = 0;
    int64_t next_ = 0, last_ = -1;
    bool playing_ = false, ending_ = false;
    int64_t first_at_ = 0;   // when the packet that starts a new spell came in
    int missed_ = 0;         // packets made up in a row
    int length_ = 960;       // samples in the last packet
    // How long before its turn a packet came at worst, in ms: of this second and of the ones before.
    static constexpr int kSeconds = 8;
    double least_[kSeconds] = {};
    int counted_ = 0;
    int64_t lossy_until_ = 0;
    bool lossy_ = false;
    Counts counts_;
    double loud_ = 0, gain_ = 1;  // how loud they speak, in dB, 0 until known; and what evens it out
    double base_ = 0, late_ = 0;  // the quickest way here, and how much later packets come at worst
    bool timed_ = false, even_ = false;
    const bool stream_;
    Slew slew_;
    double longer_ = 0;  // how much slower a stream is played now, so that more of it waits
};

inline bool is_silence(const uint8_t* p, size_t n) { return n == 3 && p[0] == 0xF8 && p[1] == 0xFF && p[2] == 0xFE; }
