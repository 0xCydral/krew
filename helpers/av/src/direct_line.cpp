#include "direct_line.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

#include <sodium.h>

namespace direct {

namespace {

constexpr int64_t kKeepUs = 2500000;  // sent pictures stay this long, to be sent again
constexpr int kLongQueueMs = 600;     // more than this waits: the encoder ran away from the line
constexpr int64_t kLeastHoldUs = 150000, kMostHoldUs = 400000;
constexpr int64_t kGiveUpUs = 700000;  // after a picture's time, then only a new one helps
constexpr int64_t kFrozenUs = 100000;
constexpr size_t kMostComing = 400, kMostRoom = 48 << 20;
constexpr int64_t kLongHole = 12;
constexpr int64_t kToEar = 30000;  // what Voice keeps waiting of a sound that comes evenly
// How fast the sound follows when the pictures are held longer or shorter, millionths of a second in one: slower than Voice can
// play slower, or what waits there runs dry. A word that comes a little beside its picture is not noticed, a hole is.
constexpr int64_t kSoundFollows = 2000, kSoundJumps = 500000;
constexpr uint32_t kFarAhead = 2000, kLastNumber = 0xFFF00000;

size_t pieces_of(size_t size) { return (size + kPiece - 1) / kPiece; }

void put64(uint8_t* p, uint64_t v)
{
    put32(p, uint32_t(v >> 32));
    put32(p + 4, uint32_t(v));
}

} // namespace

// ---- sealing

Session::Session(uint32_t tag, const uint8_t send[32], const uint8_t receive[32]) : tag_(tag)
{
    memcpy(send_, send, 32);
    memcpy(receive_, receive, 32);
}

Session::~Session()
{
    sodium_memzero(send_, sizeof send_);
    sodium_memzero(receive_, sizeof receive_);
}

Bytes Session::seal(const Bytes& plain, uint16_t& number)
{
    Bytes out(16 + plain.size() + 16);
    out[0] = 'K';
    out[1] = 'D';
    out[2] = kSealedType;
    out[3] = 1;
    put32(&out[4], tag_);
    put64(&out[8], next_);
    number = uint16_t(next_++);
    uint8_t nonce[12] = {};
    memcpy(nonce + 4, &out[8], 8);
    crypto_aead_chacha20poly1305_ietf_encrypt(&out[16], nullptr, plain.data(), plain.size(), out.data(), 16, nullptr, nonce, send_);
    return out;
}

bool Session::open(const uint8_t* p, size_t n, Bytes& plain, uint64_t& number)
{
    if (n <= kSealed || n > kMtu || be32(p + 4) != tag_) return false;
    number = uint64_t(be32(p + 8)) << 32 | be32(p + 12);
    constexpr uint64_t window = 63 * 64;
    if (!number || number + window <= newest_) return false;
    auto slot = [&](uint64_t k) -> uint64_t& { return seen_[k / 64 % 64]; };
    if (number <= newest_ && (slot(number) >> number % 64 & 1)) return false;
    plain.resize(n - kSealed);
    uint8_t nonce[12] = {};
    memcpy(nonce + 4, p + 8, 8);
    if (crypto_aead_chacha20poly1305_ietf_decrypt(plain.data(), nullptr, nullptr, p + 16, n - 16, p, 16, nonce, receive_) != 0) return false;
    if (number > newest_) {
        if (number - newest_ >= window) seen_.fill(0);
        else
            for (uint64_t w = newest_ / 64 + 1; w <= number / 64; ++w) seen_[w % 64] = 0;
        newest_ = number;
    }
    slot(number) |= uint64_t(1) << number % 64;
    return true;
}

// ---- sending

Outlet::Outlet(int ceiling)
{
    cc_.reset(ceiling);
    cc_.loss_from_arrivals(false);  // told by line() instead, over a longer time
    set_ceiling(ceiling);
}

void Outlet::set_ceiling(int bps)
{
    cc_.on_remb(bps * 1.1, 0);  // the word of a server that is not there: more than 8 Mbit/s is fine
    cc_.set_ceiling(bps);
}

double Outlet::share_parity() const { return loss_slow_ > 0.02 ? std::clamp(loss_slow_ * 2.5, 0.05, 0.20) : 0; }

int Outlet::queue_ms() const { return int(Pacer::backlog_ms(queued_, cc_.pace_bps())); }

int Outlet::encoder_bps() const
{
    double heads = double(kPiece) / double(kMtu + 28);
    double sound = taken_at_ - sound_at_ < 2000000 && sound_at_ ? 450000 : 0;
    // The pace stays near what the line has carried lately; much more than it takes would only stand here and come late.
    // While nothing stands here a little more is asked for, or the pace would never find out that there is room.
    int waits = queue_ms();
    double line = std::min<double>(cc_.target_bps(), cc_.pace_bps() * (waits < 20 ? 1.25 : 1.0));
    double left = std::max(200000.0, line * heads - sound) / (1 + share_parity() + loss_slow_);
    if (waits > 40) left *= waits > 150 ? 0.5 : waits > 80 ? 0.7 : 0.85;
    return int(left);
}

void Outlet::picture(std::shared_ptr<const Picture> p, int64_t now)
{
    if (p->data.empty() || p->data.size() > kMostPicture) return;
    std::erase_if(kept_, [&](auto& k) { return now - k.second.p->at_us > kKeepUs; });
    if (p->key) {
        starved_ = false;
        key_at_ = now;
    }
    if (starved_) return;
    if (queue_ms() > kLongQueueMs) {
        // Nothing of this would come in time. What has begun goes too: a key picture makes it all new.
        queue_.clear();
        queued_ = 0;
        starved_ = !p->key;
        if (starved_) {
            wants_key_ = true;
            return;
        }
    }
    size_t n = pieces_of(p->data.size());
    double share = share_parity();
    int parity = share > 0 ? std::clamp(int(std::ceil(double(n) * share)), 1, 255) : 0;
    kept_[++number_] = {p, parity, {}};
    for (size_t i = 0; i < n + size_t(parity); ++i) queue_.push_back({p, number_, uint16_t(i), uint8_t(parity), false});
    queued_ += (n + size_t(parity)) * (kMtu + 28);
}

void Outlet::sound(const Bytes& opus, int64_t at, int64_t now)
{
    if (opus.empty() || opus.size() > kMostSound) return;
    Bytes b(kSoundHead);
    b[0] = kSound;
    put16(&b[1], ++sound_number_);
    put32(&b[3], uint32_t(at / 100));
    b.insert(b.end(), opus.begin(), opus.end());
    sound_at_ = now;
    urgent_.push_back(b);
    // On a line that loses packets each goes twice, forty milliseconds apart: it is little beside the
    // pictures, and a hole in the sound is noticed more than one in them.
    if (loss_slow_ > 0.01 && sounds_.size() > 2) urgent_.push_back(sounds_[sounds_.size() - 2].packet);
    sounds_.push_back({sound_number_, std::move(b)});
    if (sounds_.size() > 100) sounds_.pop_front();
}

void Outlet::sound_again(const uint8_t* p, size_t n)
{
    for (; n >= 2; p += 2, n -= 2)
        for (auto& s : sounds_)
            if (s.number == be16(p) && urgent_.size() < 200) urgent_.push_back(s.packet);
}

void Outlet::key_wanted(bool waiting, int64_t now)
{
    if (key_at_ && now - key_at_ < rtt_ms_ * 1000 + 300000) return;  // one is on its way
    wants_key_ = true;
    if (!waiting) return;
    // The line is for the key picture now, not for what it makes useless.
    queue_.clear();
    again_.clear();
    queued_ = 0;
    starved_ = true;
}

void Outlet::new_source()
{
    // What is waiting still goes, so that nothing is missing before the key picture.
    starved_ = wants_key_ = true;
    key_at_ = 0;
}

Bytes Outlet::write(const Item& i)
{
    auto& data = i.p->data;
    size_t n = pieces_of(data.size());
    Bytes b(kPieceHead);
    b[0] = kPicture;
    b[1] = uint8_t((i.p->key ? 1 : 0) | (i.again ? 2 : 0));
    b[2] = uint8_t(i.p->codec);
    b[3] = i.parity;
    put32(&b[4], i.number);
    put16(&b[8], i.index);
    put16(&b[10], uint16_t(n));
    put32(&b[12], uint32_t(data.size()));
    put32(&b[16], uint32_t(i.p->at_us / 100));
    if (i.index < n) {
        size_t from = i.index * kPiece, to = std::min(from + kPiece, data.size());
        b.insert(b.end(), data.begin() + ptrdiff_t(from), data.begin() + ptrdiff_t(to));
        return b;
    }
    // Every so-many-th piece together: a burst of losses falls into different groups.
    b.resize(kPieceHead + std::min(kPiece, data.size()));
    for (size_t k = i.index - n; k < n; k += i.parity) {
        size_t from = k * kPiece, to = std::min(from + kPiece, data.size());
        for (size_t x = from; x < to; ++x) b[kPieceHead + x - from] ^= data[x];
    }
    return b;
}

bool Outlet::take(Bytes& plain, int64_t now)
{
    taken_at_ = now;
    if (!urgent_.empty()) {
        plain = std::move(urgent_.front());
        urgent_.pop_front();
        return true;
    }
    if (queue_.empty() && again_.empty()) {
        sending_ = false;
        return false;
    }
    if (!std::exchange(sending_, true)) pacer_.begin(now);
    if (int64_t late = pacer_.tick(now, cc_.pace_bps()); late > 10000) cc_.on_own_delay(now, late);
    if (!pacer_.may(kMtu + 28)) return false;
    bool first = !again_.empty();
    Item i = std::move(first ? again_.front() : queue_.front());
    if (first) {
        again_.pop_front();
        ++sent_again_;
    }
    else {
        queue_.pop_front();
        queued_ -= std::min(queued_, kMtu + 28);
    }
    plain = write(i);
    return true;
}

void Outlet::sent(uint16_t number, size_t payload, int64_t now)
{
    cc_.on_sent(number, now, payload + 28);
    pacer_.spend(payload + 28);
    gone_ += double(payload + 28);
    if (!gone_since_) gone_since_ = now;
    if (double us = double(now - gone_since_); us > 500000) {
        gone_bps_ = gone_ * 8e6 / us;
        gone_ = 0;
        gone_since_ = now;
    }
}

int64_t Outlet::wait_us()
{
    if (!urgent_.empty()) return 0;
    if (queue_.empty() && again_.empty()) return 1000000;
    return pacer_.may(kMtu + 28) ? 0 : pacer_.wait_us(kMtu + 28);
}

void Outlet::arrivals(const uint8_t* p, size_t n, int64_t now)
{
    Feedback f;
    rtcp_parse(p, n, f);
    if (!f.arrivals.empty()) cc_.on_twcc(f.arrivals, now);
}

void Outlet::again(const uint8_t* p, size_t n, int64_t now)
{
    for (; n >= 6; p += 6, n -= 6) {
        auto it = kept_.find(be32(p));
        if (it == kept_.end()) continue;
        auto& k = it->second;
        size_t count = pieces_of(k.p->data.size()), from = be16(p + 4), to = from + 1;
        if (from == 0xFFFF) from = 0, to = count;
        for (size_t i = from; i < to && i < count && again_.size() < 2000; ++i) {
            auto& at = k.again[uint16_t(i)];
            if (at && now - at < rtt_ms_ * 700) continue;
            at = now;
            again_.push_back({k.p, it->first, uint16_t(i), uint8_t(k.parity), true});
        }
    }
}

void Outlet::line(int rtt, double loss, int64_t now)
{
    rtt_ms_ = std::clamp(rtt, 1, 2000);
    cc_.set_rtt(rtt_ms_);
    loss = std::clamp(loss, 0.0, 1.0);
    loss_slow_ += (loss - loss_slow_) * (loss > loss_slow_ ? 0.15 : 0.03);
    losses_.push_back(loss);
    if (losses_.size() > 100) losses_.pop_front();
    // Some lines lose a few packets however little is sent. Only what is lost beyond that says that
    // we send too much.
    std::vector<double> sorted(losses_.begin(), losses_.end());
    auto middle = sorted.begin() + ptrdiff_t(sorted.size() / 2);
    std::nth_element(sorted.begin(), middle, sorted.end());
    cc_.on_loss(std::max(0.0, loss - std::min(*middle, 0.12)), now);
}

// ---- receiving

void Gauge::packet(uint64_t number)
{
    if (!newest_) before_ = number - 1;
    newest_ = std::max(newest_, number);
    ++got_;
}

double Gauge::tick()
{
    last_.push_back({newest_ - before_, got_});
    before_ = newest_;
    got_ = 0;
    if (last_.size() > 5) last_.pop_front();
    double sent = 0, got = 0;
    for (auto& [s, g] : last_) sent += double(s), got += double(g);
    return sent > 0 ? std::clamp(1 - got / sent, 0.0, 1.0) : 0;
}

size_t Inlet::length(const Coming& c, size_t index)
{
    if (index >= c.pieces) return std::min<size_t>(kPiece, c.size);
    return std::min(kPiece, c.size - index * kPiece);
}

void Inlet::restart()
{
    coming_.clear();
    room_ = 0;
    any_ = false;
    need_key();
}

void Inlet::piece(const uint8_t* p, size_t n, int64_t now)
{
    if (n <= kPieceHead || p[0] != kPicture) return;
    bool key = p[1] & 1, again = p[1] & 2;
    auto codec = Codec(p[2]);
    if (codec != Codec::H264 && codec != Codec::H265 && codec != Codec::AV1) return;
    uint8_t parity = p[3];
    uint32_t number = be32(p + 4), size = be32(p + 12);
    uint16_t index = be16(p + 8), count = be16(p + 10);
    int64_t at = int64_t(be32(p + 16)) * 100;
    if (!size || size > kMostPicture || pieces_of(size) != count || index >= count + parity) return;
    if (number > kLastNumber) return;  // two years of pictures: nothing here has to think of a wrap
    n -= kPieceHead;
    p += kPieceHead;

    if (any_ && (int64_t(number) - last_ > kFarAhead || int64_t(last_) - number > kFarAhead)) restart();
    if (!any_) {
        any_ = true;
        next_ = last_ = number;
    }
    if (number < next_) return;
    // Pictures nothing came of yet are missing as well.
    for (uint32_t k = std::max(last_ + 1, next_); k < number; ++k) {
        auto& c = coming_[k];
        c.last_us = now;
        c.at_us = at;
    }
    // After a hole this long, sending all of it again would only be in the way of what comes next.
    if (!waiting_ && int64_t(number) - last_ > kLongHole) need_key();
    last_ = std::max(last_, number);
    if (coming_.size() > kMostComing) return restart();
    auto& c = coming_[number];
    if (!c.size) {
        size_t room = size_t(count) * kPiece;
        if (room_ + room > kMostRoom) return restart();
        room_ += room;
        c.at_us = at;
        c.size = size;
        c.pieces = count;
        c.parity = parity;
        c.key = key;
        c.codec = codec;
        c.data.assign(room, 0);
        c.have.assign(count, 0);
        c.asked.clear();
    }
    else if (c.size != size || c.parity != parity || c.key != key || c.codec != codec) return;
    if (n != length(c, index)) return;
    c.last_us = now;
    told_.bytes += n;
    if (!again) measure(at, now);
    if (c.whole()) return;
    if (index < count) {
        if (c.have[index]) return;
        memcpy(c.data.data() + index * kPiece, p, n);
        c.have[index] = 1;
        c.asked.erase(index);
        if (++c.got == count) c.whole_us = now;
        else if (parity) repair(c, uint16_t(index % parity), now);
    }
    else if (c.spare.emplace(index - count, Bytes(p, p + n)).second) repair(c, uint16_t(index - count), now);
}

void Inlet::measure(int64_t at, int64_t now)
{
    if (now - least_from_ > 5000000) {
        least_[1] = least_[0];
        least_[0] = kFar;
        least_from_ = now;
    }
    least_[0] = std::min(least_[0], now - at);
}

void Inlet::sound(const uint8_t* p, size_t n, int64_t now)
{
    if (n <= kSoundHead || n > kSoundHead + kMostSound || p[0] != kSound) return;
    int64_t number = last_sound_ < 0 ? be16(p + 1) + 65536 : unwrap(be16(p + 1), last_sound_);
    if (last_sound_ >= 0 && std::abs(number - last_sound_) > 500) {
        sounds_.clear();
        no_sound_.clear();
        number = be16(p + 1) + 65536;
        next_sound_ = last_sound_ = -1;
        sound_moved_us_ = 0;
    }
    if (next_sound_ < 0) next_sound_ = last_sound_ = number;
    no_sound_.erase(number);
    if (number < next_sound_ || sounds_.contains(number) || sounds_.size() > 200) return;
    for (int64_t k = last_sound_ + 1; k < number; ++k) no_sound_[k] = {now, 0};
    last_sound_ = std::max(last_sound_, number);
    int64_t at = int64_t(be32(p + 3)) * 100;
    measure(at, now);
    sounds_[number] = {uint16_t(number), at, Bytes(p + kSoundHead, p + n)};
}

bool Inlet::next_sound(Sound& out, int64_t now)
{
    if (sounds_.empty()) return false;
    auto it = sounds_.begin();
    // In step with the picture that was taken at the same time, or on the way there.
    int64_t want = offset() + hold_us_ - kToEar, off = want - sound_wait_us_;
    int64_t most = std::clamp<int64_t>(now - sound_moved_us_, 0, 1000000) * kSoundFollows / 1000000;
    if (!sound_moved_us_ || std::abs(off) > kSoundJumps) sound_wait_us_ = want, sound_moved_us_ = now;
    else if (most > 0) sound_wait_us_ += std::clamp(off, -most, most), sound_moved_us_ = now;
    if (now < it->second.at_us + sound_wait_us_) return false;
    out = std::move(it->second);
    next_sound_ = it->first + 1;
    sounds_.erase(it);
    no_sound_.erase(no_sound_.begin(), no_sound_.lower_bound(next_sound_));
    return true;
}

std::vector<uint16_t> Inlet::missing_sounds(int64_t now)
{
    std::vector<uint16_t> out;
    for (auto& [number, a] : no_sound_) {
        if (a.tries >= 4 || now - a.at < (a.tries ? int64_t(rtt_ms_) * 1100 + 15000 : 5000) || out.size() >= 100) continue;
        a.at = now;
        ++a.tries;
        out.push_back(uint16_t(number));
    }
    return out;
}

// One piece of a group that is missing is what the parity and the others leave.
void Inlet::repair(Coming& c, uint16_t group, int64_t now)
{
    auto spare = c.spare.find(group);
    if (spare == c.spare.end()) return;
    int gone = -1;
    for (size_t i = group; i < c.pieces; i += c.parity) {
        if (c.have[i]) continue;
        if (gone >= 0) return;
        gone = int(i);
    }
    if (gone < 0) return;
    Bytes x = std::move(spare->second);
    c.spare.erase(spare);
    for (size_t i = group; i < c.pieces; i += c.parity)
        if (int(i) != gone)
            for (size_t k = 0, n = length(c, i); k < n; ++k) x[k] ^= c.data[i * kPiece + k];
    memcpy(c.data.data() + size_t(gone) * kPiece, x.data(), length(c, size_t(gone)));
    c.have[size_t(gone)] = 1;
    c.asked.erase(uint16_t(gone));
    ++told_.repaired;
    if (++c.got == c.pieces) c.whole_us = now;
}

void Inlet::drop_before(uint32_t number)
{
    while (!coming_.empty() && coming_.begin()->first < number) {
        room_ -= std::min(room_, size_t(coming_.begin()->second.pieces) * kPiece);
        coming_.erase(coming_.begin());
    }
    next_ = number;
}

void Inlet::deliver(Frame& out, Codec& codec, int64_t now)
{
    uint32_t number = coming_.begin()->first;
    auto& c = coming_.begin()->second;
    out = {};
    c.data.resize(c.size);
    out.data = std::move(c.data);
    out.key = c.key;
    out.time = uint32_t(c.at_us * 9 / 100);
    codec = c.codec;
    ++told_.pictures;
    told_.delay_us = now - c.at_us;
    // How long this one would have needed to be held to come in time, and a little more.
    need_us_ = std::max(need_us_ - 100, c.whole_us - c.at_us - offset() + 10000);
    int rounds = loss_ < 0.002 ? 1 : loss_ < 0.02 ? 2 : 3;
    int64_t want = std::clamp(std::max(int64_t(rounds) * (rtt_ms_ + 30) * 1000, need_us_), kLeastHoldUs, kMostHoldUs);
    hold_us_ += std::clamp<int64_t>(want - hold_us_, -500, 4000);
    if (shown_us_) {
        int64_t gap = now - shown_us_;
        if (number == shown_ + 1) gap -= c.at_us - shown_at_;  // a source that stands still is no freeze
        if (gap > kFrozenUs) {
            ++told_.freezes;
            told_.frozen_ms += gap / 1000;
        }
    }
    shown_us_ = now;
    shown_at_ = c.at_us;
    shown_ = number;
    drop_before(number + 1);
}

bool Inlet::next(Frame& out, Codec& codec, int64_t now)
{
    if (coming_.empty()) return false;
    auto& first = coming_.begin()->second;
    if (!waiting_ && coming_.begin()->first == next_ && first.whole()) {
        if (now < due(first)) return false;
        deliver(out, codec, now);
        return true;
    }
    // A whole key picture needs nothing of what came before it. Once its time has come, waiting for
    // that is over.
    for (auto& [number, c] : coming_) {
        if (!c.key || !c.whole()) continue;
        if (now < due(c)) break;
        drop_before(number);
        waiting_ = wants_key_ = false;
        deliver(out, codec, now);
        return true;
    }
    if (waiting_) return false;
    int64_t late = now - due(first);
    if (late > 100000) wants_key_ = true;
    if (late > kGiveUpUs) {
        ++told_.given_up;
        need_key();
    }
    return false;
}

std::vector<std::pair<uint32_t, uint16_t>> Inlet::missing(int64_t now)
{
    std::vector<std::pair<uint32_t, uint16_t>> out;
    constexpr size_t most = 360;
    int64_t pause = int64_t(rtt_ms_) * 1100 + 15000;
    for (auto& [number, c] : coming_) {
        if (c.whole() || (waiting_ && !c.key)) continue;
        // Its last pieces may still be under way, and packets overtake each other a little.
        if (now - c.last_us < (number < last_ ? 4000 : 25000)) continue;
        auto ask = [&, n = number](uint16_t index) {
            auto& a = c.asked[index];
            if (a.tries >= 8 || (a.tries && now - a.at < pause) || out.size() >= most) return;
            a.at = now;
            ++a.tries;
            ++told_.asked;
            out.push_back({n, index});
        };
        if (!c.size) ask(0xFFFF);
        else
            for (uint16_t i = 0; i < c.pieces; ++i)
                if (!c.have[i]) ask(i);
    }
    return out;
}

bool Inlet::take_wants_key(int64_t now)
{
    if (!wants_key_ || (key_asked_ && now - key_asked_ < std::max<int64_t>(400000, int64_t(rtt_ms_) * 2000))) return false;
    key_asked_ = now;
    wants_key_ = waiting_;
    return true;
}

void Inlet::line(int rtt, double loss)
{
    rtt_ms_ = std::clamp(rtt, 1, 2000);
    loss_ += (loss - loss_) * (loss > loss_ ? 0.2 : 0.03);
}

} // namespace direct
