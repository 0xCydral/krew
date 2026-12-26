#include "voice.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

#include "rtp.hpp"
#include "sound.hpp"

Voice::Voice(bool stream) : stream_(stream)
{
    int err;
    opus_ = opus_decoder_create(kRate, 2, &err);
}

namespace {
// How long before its turn a packet should come, at worst: less runs dry, more is only late.
constexpr double kLittle = 12, kMuch = 30;
// On a line that loses packets the one after the lost one has to be there when it is missed, for it carries what
// was in it once more.
constexpr double kRepair = 20;
constexpr int64_t kLossyUs = 30000000;
constexpr double kNone = 1e9;
// A stream is played by so much slower or faster at most, a twentieth of a semitone, and gets there in a fifth of a second.
constexpr double kMostLonger = 0.003, kLongerStep = 0.0003;
} // namespace

Voice::~Voice() { opus_decoder_destroy(opus_); }

void Voice::packet(uint16_t seq16, uint32_t time, const uint8_t* opus, size_t size, int64_t now)
{
    if (size == 0 || size > 4000) return;
    std::lock_guard lock(m_);
    int64_t seq = last_ < 0 ? seq16 + 65536 : unwrap(seq16, last_);
    if (last_ >= 0 && std::abs(seq - last_) > 1000) {  // they started anew
        waiting_.clear();
        playing_ = false;
        timed_ = false;
        seq = seq16 + 65536;
    }
    if (playing_ && seq < next_) {
        late_ = std::min(200.0, late_ + 10);
        return;
    }

    double way = double(now) / 1000 - double(int32_t(time)) / 48;
    if (!timed_ || way < base_ || way > base_ + 2000) base_ = way;
    timed_ = true;
    late_ = std::max(late_ * 0.998, std::min(200.0, way - base_));
    base_ += 0.01;

    lossy_ = now < lossy_until_;
    if (playing_ && seq > last_) {
        least_[0] = std::min(least_[0], double((seq - next_) * length_ + int64_t(pcm_.size() - at_) / 2) / 48);
        if (++counted_ >= 50) {
            counted_ = 0;
            std::copy_backward(least_, least_ + kSeconds - 1, least_ + kSeconds);
            least_[0] = kNone;
        }
    }
    if (waiting_.empty() && !playing_) first_at_ = now;
    last_ = std::max(last_, seq);
    waiting_.try_emplace(seq, Packet{time, Bytes(opus, opus + size)});
    if (waiting_.size() > 100) waiting_.erase(waiting_.begin());
}

void Voice::decode_next()
{
    pcm_.clear();
    at_ = 0;
    auto it = waiting_.begin();
    if (it != waiting_.end() && it->first > next_ + 25) next_ = it->first;  // a hole nobody can fill
    float* out;
    auto room = [&](int samples) {
        pcm_.resize(size_t(samples) * 2);
        return pcm_.data();
    };
    int n = 0;
    if (it != waiting_.end() && it->first == next_) {
        auto& d = it->second.data;
        ending_ = is_silence(d.data(), d.size());
        out = room(5760);
        n = opus_decode_float(opus_, d.data(), int(d.size()), out, 5760, 0);
        if (n > 0) length_ = n;
        waiting_.erase(it);
        missed_ = 0;
        ++next_;
    }
    else if (it != waiting_.end()) {
        out = room(length_);
        auto& d = it->second.data;
        n = opus_decode_float(opus_, it->first == next_ + 1 ? d.data() : nullptr,
                              it->first == next_ + 1 ? int(d.size()) : 0, out, length_, it->first == next_ + 1);
        lossy_until_ = now_us() + kLossyUs;
        ++(it->first == next_ + 1 ? counts_.repaired : counts_.made_up);
        ++missed_;
        ++next_;
    }
    else if (!ending_ && missed_ < 5) {
        // Nothing has come: make a little up. It does not count as a number passed over, for the
        // packet may merely be late.
        out = room(length_);
        n = opus_decode_float(opus_, nullptr, 0, out, length_, 0);
        ++counts_.made_up;
        if (++missed_ == 1) late_ = std::min(200.0, late_ + 20);
    }
    else playing_ = false;
    pcm_.resize(n > 0 ? size_t(n) * 2 : 0);
    // What a stranger's packet decodes to can be far too loud, or no number at all.
    for (float& v : pcm_) v = std::isfinite(v) ? std::clamp(v, -1.0f, 1.0f) : 0.0f;
    if (n <= 0 && playing_) pcm_.assign(size_t(length_) * 2, 0.0f);
}

// Plays a swing of the voice twice, or leaves one out, where the next one is like it: nobody hears that, and what
// waits gets more or less. So a clock that runs differently, or a line that got worse or better, makes no gap.
bool Voice::stretch(bool shorter)
{
    constexpr int kFade = 240, kShort = 120, kLong = 480;  // 5 ms; and swings of 2.5 to 10 ms
    int n = int(pcm_.size() / 2);
    if (n < kLong + kFade) return false;
    const float* p = pcm_.data();
    auto sum = [&](int at, int by) {
        double s = 0;
        for (int i = 0; i < 2 * kFade; ++i) s += double(p[2 * at + i]) * p[2 * by + i];
        return s;
    };
    double here = sum(0, 0), best = 0;
    int swing = 0;
    for (int by = kShort; by <= kLong; ++by) {
        double like = sum(0, by) / std::sqrt(here * sum(by, by) + 1e-12);
        if (like > best) best = like, swing = by;
    }
    bool silent = here / (2 * kFade) < 1e-6;
    if (silent) swing = kLong;
    else if (best < 0.85) return false;
    std::vector<float> out;
    out.reserve(pcm_.size() + size_t(2 * swing));
    if (!shorter) out.insert(out.end(), p, p + 2 * swing);
    // From one swing over into the other.
    const float *a = shorter ? p : p + 2 * swing, *b = shorter ? p + 2 * swing : p;
    for (int i = 0; i < kFade; ++i) {
        float w = 0.5f - 0.5f * float(std::cos(M_PI * (i + 0.5) / kFade));
        for (int c = 0; c < 2; ++c) out.push_back(a[2 * i + c] * (1 - w) + b[2 * i + c] * w);
    }
    out.insert(out.end(), b + 2 * kFade, p + pcm_.size());
    pcm_.swap(out);
    double by = (shorter ? -swing : swing) / 48.0;
    for (double& l : least_) l += by;
    ++counts_.stretched;
    return true;
}

// Follows how loud they are while they speak, over some seconds, and never by more than makes a whisper of a shout
// into a voice: pauses and the room between the words are left alone.
void Voice::even_out()
{
    if (pcm_.empty()) return;
    double sum = 0;
    for (float v : pcm_) sum += double(v) * v;
    double db = 10 * std::log10(sum / double(pcm_.size()) + 1e-12);
    if (even_ && db > -50) {
        if (loud_ == 0) loud_ = db;
        // Loud at once, soft slowly: the ends of words are no reason to turn somebody up.
        else if (db > loud_) loud_ += (db - loud_) * 0.06;
        else if (db > loud_ - 15) loud_ += (db - loud_) * 0.008;
    }
    double want = even_ && loud_ != 0 ? std::pow(10, std::clamp(-22 - loud_, -14.0, 14.0) / 20) : 1;
    if (want == 1 && gain_ == 1) return;
    double from = gain_, step = std::clamp(want / from, 0.93, 1.02);
    gain_ = std::abs(from * step - want) < 0.001 ? want : from * step;
    size_t n = pcm_.size() / 2;
    for (size_t i = 0; i < n; ++i) {
        float g = float(from + (gain_ - from) * double(i + 1) / double(n));
        for (size_t c = 2 * i; c < 2 * i + 2; ++c) {
            float v = pcm_[c] * g, a = std::abs(v);
            // Round where it would be too loud, not cut.
            pcm_[c] = a <= 0.7f ? v : std::copysign(0.7f + 0.3f * std::tanh((a - 0.7f) / 0.3f), v);
        }
    }
}

void Voice::keep_up()
{
    bool still = missed_ > 0 || ending_;
    if (still && !stream_) return;
    // More at once, less only when nothing has come later for a while: a line that was uneven will be again, and a
    // gap is worse than a wait.
    double lately = std::min(least_[0], least_[1]), least = *std::min_element(least_, least_ + kSeconds);
    double more = lossy_ ? kRepair : 0;
    if (stream_) {
        double want = lately < kLittle + more ? kMostLonger : least_[2] < kNone / 2 && least > kMuch + more ? -kMostLonger : 0;
        if (!still) longer_ += std::clamp(want - longer_, -kLongerStep, kLongerStep);
        if (std::abs(longer_) < kLongerStep / 2) longer_ = 0;
        size_t was = pcm_.size();
        slew_.run(pcm_, longer_);
        for (float& v : pcm_) v = std::clamp(v, -1.0f, 1.0f);  // between two loud ones it may go beyond both
        if (longer_ == 0) return;
        double by = (double(pcm_.size()) - double(was)) / 96;
        for (double& l : least_) l += by;
        ++counts_.stretched;
        return;
    }
    if (lately < kLittle + more) stretch(false);
    else if (least_[2] < kNone / 2 && least > kMuch + more) stretch(true);
}

Voice::Counts Voice::counts()
{
    std::lock_guard lock(m_);
    return counts_;
}

double Voice::held_ms()
{
    std::lock_guard lock(m_);
    return playing_ ? double((last_ + 1 - next_) * length_ + int64_t(pcm_.size() - at_) / 2) / 48 : 0;
}

void Voice::mix(float* out, int frames, float gain, double* energy, bool even)
{
    std::lock_guard lock(m_);
    even_ = even;
    size_t need = size_t(frames) * 2;
    while (need > 0) {
        if (at_ == pcm_.size()) {
            double target = std::clamp(late_ + 30 + (lossy_ ? kRepair : 0), 30.0, 220.0);
            double has = double(waiting_.size()) * length_ / 48;
            if (!playing_) {
                pcm_.clear();
                at_ = 0;
                if (waiting_.empty()) return;
                if (has < target && double(now_us() - first_at_) / 1000 < target) return;
                playing_ = true;
                ending_ = false;
                missed_ = 0;
                next_ = waiting_.begin()->first;
                std::fill(least_, least_ + kSeconds, kNone);
                counted_ = 0;
                slew_.restart();
                longer_ = 0;
            }
            // So much cannot be made up for by swings in good time.
            if (has > target + 250 && waiting_.begin()->first == next_) {
                ++next_;
                waiting_.erase(waiting_.begin());
                std::fill(least_, least_ + kSeconds, kNone);
                ++counts_.dropped;
            }
            decode_next();
            keep_up();
            even_out();
            if (pcm_.empty()) continue;
        }
        size_t n = std::min(need, pcm_.size() - at_);
        const float* from = pcm_.data() + at_;
        if (energy) {
            double e = *energy;
            for (size_t i = 0; i < n; ++i) e += double(from[i]) * from[i];
            *energy = e;
        }
        if (gain > 0)
            for (size_t i = 0; i < n; ++i) out[i] += from[i] * gain;
        out += n;
        at_ += n;
        need -= n;
    }
}
