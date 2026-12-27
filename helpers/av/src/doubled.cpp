#include "doubled.hpp"

#include "os.hpp"

#include <algorithm>
#include <cmath>
#include <complex>

extern "C" {
#include <libavutil/mem.h>
#include <libavutil/tx.h>
}

namespace {

constexpr double kSharp = 10;      // times the usual unevenness; a game alone was never above 8
constexpr int kLooks = 8, kSure = 4;  // of the last looks with voices in them, so many must agree
constexpr int kNear = Doubled::kSlow / 50;  // 20 ms: a buffer that grows or shrinks moves the place a little

// FFmpeg's transforms are written in assembler, whose functions stand in no table of Windows' Control Flow Guard: called
// through a pointer from guarded code, the program is ended at the first one. So these calls, and only these, go unguarded.
// The pointer comes from FFmpeg a moment after the start and is changed by nothing.
#ifdef _WIN32
__attribute__((guard(nocf), noinline))
#endif
void transform(av_tx_fn fn, AVTXContext* tx, std::complex<float>* to, std::complex<float>* from)
{
    fn(tx, to, from, sizeof(std::complex<float>));
}

} // namespace

struct Doubled::Fft {
    AVTXContext *there = nullptr, *back = nullptr;
    av_tx_fn there_fn = nullptr, back_fn = nullptr;
    std::complex<float>*a, *b, *out;
    Fft()
    {
        float one = 1;
        av_tx_init(&there, &there_fn, AV_TX_FLOAT_FFT, 0, kSize, &one, 0);
        av_tx_init(&back, &back_fn, AV_TX_FLOAT_FFT, 1, kSize, &one, 0);
        for (auto p : {&a, &b, &out}) *p = static_cast<std::complex<float>*>(av_calloc(kSize, sizeof(std::complex<float>)));
    }
    ~Fft()
    {
        av_tx_uninit(&there);
        av_tx_uninit(&back);
        for (auto p : {a, b, out}) av_free(p);
    }
};

Doubled::Doubled() : call_(kSize), stream_(kSize) {}
Doubled::~Doubled() = default;

void Doubled::hear(const float* call, const float* stream, int frames)
{
    // Four samples become one; two gentle low passes are enough, for only what is below 4 kHz is looked at.
    for (int i = 0; i < frames; ++i) {
        double c = (call[2 * i] + call[2 * i + 1]) * 0.5, s = (stream[2 * i] + stream[2 * i + 1]) * 0.5;
        low_call_[0] += 0.45 * (c - low_call_[0]);
        low_call_[1] += 0.45 * (low_call_[0] - low_call_[1]);
        low_stream_[0] += 0.45 * (s - low_stream_[0]);
        low_stream_[1] += 0.45 * (low_stream_[0] - low_stream_[1]);
        sum_call_ += float(low_call_[1]);
        sum_stream_ += float(low_stream_[1]);
        if (++phase_ < 4) continue;
        call_[at_] = sum_call_ / 4;
        stream_[at_] = sum_stream_ / 4;
        at_ = (at_ + 1) % kSize;
        phase_ = 0;
        sum_call_ = sum_stream_ = 0;
        ++fresh_;
    }
}

Doubled::Sounds Doubled::take()
{
    fresh_ = 0;
    Sounds s{std::vector<float>(kSize), std::vector<float>(kSize)};
    std::rotate_copy(call_.begin(), call_.begin() + ptrdiff_t(at_), call_.end(), s.call.begin());
    std::rotate_copy(stream_.begin(), stream_.begin() + ptrdiff_t(at_), stream_.end(), s.stream.begin());
    return s;
}

bool Doubled::look(const Sounds& s)
{
    strength_ = 0;
    // Somebody must have spoken, and the stream must not be silent.
    auto loud = [](const float* p, int n) {
        int parts = 0;
        for (int i = 0; i + 120 <= n; i += 120) {
            double e = 0;
            for (int k = 0; k < 120; ++k) e += double(p[i + k]) * p[i + k];
            parts += e / 120 > 1e-6;  // -60 dB
        }
        return parts;
    };
    constexpr int kMost = kSize - kPart;  // the longest delay, 1.73 s
    heard_ = loud(s.stream.data() + kMost, kPart) >= 30;
    judged_ = heard_ && loud(s.call.data(), kSize) >= 40;
    if (!judged_) return false;

    if (!fft_) fft_ = std::make_unique<Fft>();  // many never get this far
    auto& f = *fft_;
    for (int i = 0; i < kSize; ++i) {
        f.a[i] = s.call[size_t(i)];
        // Soft edges; the rest is empty, so that every delay up to the longest is tried with all of the part.
        double w = i < kMost ? 0 : 0.5 - 0.5 * std::cos(2 * M_PI * (i - kMost) / kPart);
        f.b[i] = float(s.stream[size_t(i)] * w);
    }
    transform(f.there_fn, f.there, f.out, f.a);
    std::copy(f.out, f.out + kSize, f.a);
    transform(f.there_fn, f.there, f.out, f.b);
    std::copy(f.out, f.out + kSize, f.b);
    // Every pitch counts alike, or the loudest hum would decide.
    for (int i = 0; i < kSize; ++i) {
        double hz = double(std::min(i, kSize - i)) * kSlow / kSize;
        auto both = f.b[i] * std::conj(f.a[i]);
        float size = std::abs(both);
        f.a[i] = hz < 150 || hz > 4000 || size < 1e-12f ? 0.0f : both / size;
    }
    transform(f.back_fn, f.back, f.out, f.a);
    double sum = 0, best = 0;
    int place = -1;
    for (int i = 0; i < kMost; ++i) {
        double v = f.out[i].real();
        sum += v * v;
        if (std::abs(v) > best) best = std::abs(v), place = i;
    }
    strength_ = best / std::sqrt(sum / kMost + 1e-30);
    places_.push_back(strength_ > kSharp ? place : -1);
    if (places_.size() > kLooks) places_.erase(places_.begin());
    if (places_.back() < 0) return false;
    int same = 0;
    for (int p : places_) same += p >= 0 && std::abs(p - place) <= kNear;
    if (same < kSure) return false;
    lag_ = place;
    return true;
}
