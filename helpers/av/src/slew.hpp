// Stereo sound a little longer or shorter without a cut in it: it is played so little slower or faster that nobody hears it.
// For music and games, in which no swing is like the one before it that could be left out or played twice.
#pragma once
#include <array>
#include <cmath>
#include <vector>

class Slew {
  public:
    // `longer`: 0.003 makes 1003 frames of 1000. At 0 what comes out is what came in, a third of a millisecond later.
    void run(std::vector<float>& pcm, double longer)
    {
        came_.insert(came_.end(), pcm.begin(), pcm.end());
        pcm.clear();
        const size_t frames = came_.size() / 2;
        while (size_t(at_) + kHalf < frames) {
            size_t i = size_t(at_);
            double part = at_ - double(i);
            if (part == 0) {
                pcm.push_back(came_[2 * i]);
                pcm.push_back(came_[2 * i + 1]);
            }
            else {
                double phase = part * kPhases;
                size_t p = size_t(phase);
                float w = float(phase - double(p)), l = 0, r = 0;
                const auto &a = table()[p], &b = table()[p + 1];
                const float* from = &came_[2 * (i + 1 - kHalf)];
                for (size_t k = 0; k < 2 * kHalf; ++k) {
                    float g = a[k] + (b[k] - a[k]) * w;
                    l += from[2 * k] * g;
                    r += from[2 * k + 1] * g;
                }
                pcm.push_back(l);
                pcm.push_back(r);
            }
            if (longer != 0) at_ += 1 / (1 + longer);
            else if (part == 0) at_ += 1;
            else if (at_ += 1.0005; size_t(at_) > i + 1 || at_ - double(size_t(at_)) < part) at_ = double(size_t(at_));  // on to a whole frame, and there it stays
        }
        size_t gone = size_t(at_) + 1 - kHalf;
        came_.erase(came_.begin(), came_.begin() + ptrdiff_t(2 * gone));
        at_ -= double(gone);
    }
    void restart()
    {
        came_.assign(2 * (kHalf - 1), 0.0f);
        at_ = kHalf - 1;
    }

  private:
    static constexpr size_t kHalf = 16, kPhases = 256;
    using Table = std::array<std::array<float, 2 * kHalf>, kPhases + 1>;
    static const Table& table()
    {
        static const Table all = [] {
            Table t{};
            for (size_t p = 0; p <= kPhases; ++p) {
                double sum = 0;
                for (size_t k = 0; k < 2 * kHalf; ++k) {
                    double x = double(k) - double(kHalf - 1) - double(p) / kPhases, y = M_PI * x;
                    double window = std::abs(x) >= kHalf ? 0 : 0.42 + 0.5 * std::cos(y / kHalf) + 0.08 * std::cos(2 * y / kHalf);
                    t[p][k] = float((std::abs(x) < 1e-9 ? 1 : std::sin(y) / y) * window);
                    sum += t[p][k];
                }
                for (float& v : t[p]) v = float(v / sum);
            }
            return t;
        }();
        return all;
    }
    std::vector<float> came_ = std::vector<float>(2 * (kHalf - 1), 0.0f);
    double at_ = kHalf - 1;
};
