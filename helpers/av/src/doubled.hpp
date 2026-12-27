// Finds out whether the call's voices come a second time inside the sound of a stream.
//
// Somebody who shares their screen with other programs for calls sends the call along with the game. We know
// exactly what the call plays here, so the same voice is found in the stream by where the two fit together: at one
// place, some 100 to 1500 ms later, sharp and steady. What a game or music plays fits nowhere.
#pragma once
#include <cstddef>
#include <memory>
#include <vector>

class Doubled {
  public:
    Doubled();
    ~Doubled();
    Doubled(const Doubled&) = delete;

    // What the call and the stream play at the same moment, 48 kHz stereo. Cheap.
    void hear(const float* call, const float* stream, int frames);
    // True twice a second: there is something new to look at.
    bool due() const { return fresh_ >= kStep; }
    double delay_ms() const { return double(lag_) * 1000 / kSlow; }
    double strength() const { return strength_; }  // of the last look: how far the best place stands out
    bool heard() const { return heard_; }          // in the last look the stream was not silent
    bool judged() const { return judged_; }        // and neither was the call, so that it says something
    void forget() { places_.clear(); }             // what was found so far
    // Both sounds of the last seconds, taken out so that the look is not done on the thread of the speakers.
    struct Sounds {
        std::vector<float> call, stream;
    };
    Sounds take();
    // The work, a millisecond or two. True once the voices are surely in the stream.
    bool look(const Sounds& s);

    static constexpr int kSlow = 12000;                 // samples a second it works in
    static constexpr int kSize = 32768;                 // 2.7 s of the call
    static constexpr int kPart = 12000;                 // 1 s of the stream is looked for in them
    static constexpr int kStep = kSlow / 2;

  private:
    struct Fft;
    std::unique_ptr<Fft> fft_;
    std::vector<float> call_, stream_;                  // rings of kSize
    size_t at_ = 0;
    int fresh_ = 0;
    double low_call_[2] = {}, low_stream_[2] = {};
    int phase_ = 0;
    bool heard_ = false, judged_ = false;
    float sum_call_ = 0, sum_stream_ = 0;
    int lag_ = 0;
    double strength_ = 0;
    std::vector<int> places_;                           // where the last looks found it, -1 for nowhere
};
