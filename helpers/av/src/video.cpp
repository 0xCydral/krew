#include "video.hpp"
#include "json.hpp"
#include "notes.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

extern "C" {
#include <libavcodec/avcodec.h>
}

static AVCodecID id_of(Codec c)
{
    switch (c) {
    case Codec::H264: return AV_CODEC_ID_H264;
    case Codec::H265: return AV_CODEC_ID_HEVC;
    case Codec::VP8: return AV_CODEC_ID_VP8;
    case Codec::VP9: return AV_CODEC_ID_VP9;
    case Codec::AV1: return AV_CODEC_ID_AV1;
    default: return AV_CODEC_ID_NONE;
    }
}

// The software decoders by name: the first that is there is taken.
static const AVCodec* decoder(int id)
{
    if (id == AV_CODEC_ID_AV1) return avcodec_find_decoder_by_name("libdav1d");
    static const int known[] = {AV_CODEC_ID_H264, AV_CODEC_ID_HEVC, AV_CODEC_ID_VP8, AV_CODEC_ID_VP9, AV_CODEC_ID_MPEG4,
        AV_CODEC_ID_MJPEG, AV_CODEC_ID_GIF, AV_CODEC_ID_OPUS, AV_CODEC_ID_VORBIS, AV_CODEC_ID_AAC, AV_CODEC_ID_MP3,
        AV_CODEC_ID_FLAC, AV_CODEC_ID_ALAC, AV_CODEC_ID_AC3, AV_CODEC_ID_PCM_S16LE, AV_CODEC_ID_PCM_S24LE, AV_CODEC_ID_PCM_S32LE,
        AV_CODEC_ID_PCM_F32LE, AV_CODEC_ID_PCM_U8, AV_CODEC_ID_PCM_S16BE};
    if (std::find(std::begin(known), std::end(known), id) == std::end(known)) return nullptr;
    return avcodec_find_decoder(AVCodecID(id));
}

bool can_decode(Codec c)
{
    // For tests: somebody who cannot take everything, as "AV1,H265".
    static const std::string no = getenv("KREW_AV_TEST") && getenv("KREW_AV_NO_DECODE") ? getenv("KREW_AV_NO_DECODE") : "";
    return no.find(codec_info(c).name) == std::string::npos && decoder(id_of(c)) != nullptr;
}

void close_codec(AVCodecContext* c) { avcodec_free_context(&c); }

AVCodecContext* open_decoder(int id, const void* parameters, bool live)
{
    auto codec = decoder(id);
    if (!codec) return nullptr;
    auto c = avcodec_alloc_context3(codec);
    if (!c) return nullptr;
    if (parameters && avcodec_parameters_to_context(c, static_cast<const AVCodecParameters*>(parameters)) < 0) {
        close_codec(c);
        return nullptr;
    }
    c->max_pixels = 8192 * 4608;
    c->max_samples = 48000 * 10;
    if (c->codec_type == AVMEDIA_TYPE_VIDEO) {
        c->thread_count = 4;
        if (live) {
            c->flags |= AV_CODEC_FLAG_LOW_DELAY;
            c->thread_type = FF_THREAD_SLICE;
        }
    }
    AVDictionary* options = nullptr;
    if (live && id == AV_CODEC_ID_AV1) av_dict_set(&options, "max_frame_delay", "1", 0);
    int r = avcodec_open2(c, codec, &options);
    av_dict_free(&options);
    if (r < 0) {
        close_codec(c);
        return nullptr;
    }
    return c;
}

// ---- other people's

Watcher::Watcher(std::string key, int w, int h, std::function<void()> bad, std::function<void(int, int)> sized)
  : bad_(std::move(bad)), sized_(std::move(sized)), film_(std::move(key), w, h, [this] {
        std::lock_guard lock(m_);
        poked_ = true;
        wake_.notify_one();
    })
{
    thread_ = std::thread([this] { run(); });
}

Watcher::~Watcher()
{
    {
        std::lock_guard lock(m_);
        stop_ = true;
        wake_.notify_one();
    }
    thread_.join();
}

void Watcher::frame(Codec codec, Frame frame)
{
    std::lock_guard lock(m_);
    if (bytes_ > 16 << 20 || queue_.size() > 90) {  // this machine cannot keep up: start again at a key frame
        queue_.clear();
        bytes_ = 0;
        broken_ = true;
    }
    bytes_ += frame.data.size();
    queue_.emplace_back(codec, std::move(frame));
    wake_.notify_one();
}

void Watcher::run()
{
    name_thread("av-watch");
    AVCodecContext* dec = nullptr;
    Codec now = Codec::None;
    auto pkt = av_packet_alloc();
    auto pic = av_frame_alloc();
    int w = 0, h = 0, failures = 0, count = 0;
    int64_t took = 0, took_most = 0;  // decoding and scaling, for the log
    std::unique_lock lock(m_);
    while (!stop_) {
        wake_.wait(lock, [&] { return stop_ || poked_ || !queue_.empty(); });
        if (stop_) break;
        if (std::exchange(poked_, false)) {
            lock.unlock();
            film_.flush();
            lock.lock();
            continue;
        }
        auto [codec, f] = std::move(queue_.front());
        queue_.pop_front();
        bytes_ -= std::min(bytes_, f.data.size());
        bool skip = broken_ && !f.key;
        if (f.key) broken_ = false;
        lock.unlock();
        if (skip) bad_();
        else {
            if (codec != now) {
                close_codec(dec);
                dec = open_decoder(id_of(codec), nullptr, true);
                now = codec;
            }
            if (dec && av_new_packet(pkt, int(f.data.size())) == 0) {
                memcpy(pkt->data, f.data.data(), f.data.size());
                if (f.key) pkt->flags |= AV_PKT_FLAG_KEY;
                int64_t began = now_us();
                int r = avcodec_send_packet(dec, pkt);
                av_packet_unref(pkt);
                bool got = false;
                while (r >= 0 && avcodec_receive_frame(dec, pic) == 0) {
                    got = true;
                    failures = 0;
                    if (pic->width != w || pic->height != h) sized_(w = pic->width, h = pic->height);
                    film_.offer(pic, 0);
                    av_frame_unref(pic);
                }
                took += now_us() - began;
                took_most = std::max(took_most, now_us() - began);
                if (++count >= 300) {
                    say("watch: %d pictures of %dx%d in %s, %.1f ms each (at most %.1f)", count, w, h, codec_info(codec).name, took / 1e3 / count, took_most / 1e3);
                    count = 0;
                    took = took_most = 0;
                }
                if (!got) say("watch: nothing came of a picture of %zu bytes (%d, key %d)", f.data.size(), r, int(f.key));
                if (r < 0 || (!got && ++failures > 10)) {
                    failures = 0;
                    bad_();
                }
            }
        }
        lock.lock();
    }
    lock.unlock();
    av_frame_free(&pic);
    av_packet_free(&pkt);
    close_codec(dec);
}

// ---- one source for several

Feed::Feed() : last_(av_frame_alloc()) {}

Feed::~Feed() { av_frame_free(&last_); }

void Feed::offer(AVFrame* f)
{
    std::lock_guard lock(m_);
    av_frame_unref(last_);
    av_frame_ref(last_, f);
    for (auto& [number, got] : got_) got(f);
}

int Feed::join(Camera::Got got)
{
    std::lock_guard lock(m_);
    if (last_->width > 0) got(last_);
    got_[next_] = std::move(got);
    return next_++;
}

void Feed::leave(int number)
{
    std::lock_guard lock(m_);
    got_.erase(number);
}

void Feed::size(int& w, int& h) const
{
    std::lock_guard lock(m_);
    w = last_->width;
    h = last_->height;
}

namespace {

class Fed : public Camera {
  public:
    Fed(std::shared_ptr<Feed> feed, Got got) : feed_(std::move(feed)), number_(feed_->join(std::move(got))) {}
    ~Fed() override { feed_->leave(number_); }

  private:
    std::shared_ptr<Feed> feed_;
    int number_;
};

} // namespace

std::unique_ptr<Camera> open_feed(std::shared_ptr<Feed> feed, Camera::Got got)
{
    return std::make_unique<Fed>(std::move(feed), std::move(got));
}

// ---- our own

bool Yield::add(int coarse, int64_t at, int fps)
{
    if (coarse < 0) return false;
    if (!since_) since_ = at;
    mean_ = mean_ < 0 ? coarse : mean_ + (coarse - mean_) * 2 / std::max(4, fps);
    // Measured with a game in motion: coarser than 33, a picture three quarters as wide looks better at the same rate; half as wide
    // only when that is not enough. A step makes it about 5 finer, so between these bounds it cannot swing.
    if (mean_ > (level_ ? 37 : 33) && level_ < 2 && at - since_ > 1500000) {
        // It got better for nothing: next time it waits longer.
        if (rose_ && at - rose_ < 15000000) wait_ = std::min<int64_t>(wait_ * 2, 60000000);
        ++level_;
    }
    else if (mean_ < 25 && level_ > 0 && at - since_ > wait_) {
        --level_;
        rose_ = at;
    }
    else return false;
    since_ = at;
    mean_ = -1;
    return true;
}

static void normalize(Share::Plan& plan)
{
    if (plan.w > 0) plan.w = std::clamp(plan.w, 64, 3840) / 2 * 2;
    else plan.w = 0;  // as large as the source is
    if (plan.h > 0) plan.h = std::clamp(plan.h, 64, 2160) / 2 * 2;
    else plan.h = 0;
    plan.fps = std::clamp(plan.fps, 1, 60);
}

constexpr int64_t kSelfApart = 28000;

Share::Share(Plan plan, Send send, std::function<void()> began, std::function<void(std::string)> ended,
             std::function<void(std::string)> renewed, std::function<bool()> room, Coded coded)
  : plan_(std::move(plan)), send_(std::move(send)), began_(std::move(began)), ended_(std::move(ended)),
    renewed_(std::move(renewed)), room_(std::move(room)), coded_(std::move(coded)), newest_(av_frame_alloc())
{
    normalize(plan_);
    next_plan_ = plan_;
    to_ = std::move(plan_.to);
    source_fps_ = plan_.source_fps;
    thread_ = std::thread([this] { run(); });
}

void Share::change(Plan plan)
{
    normalize(plan);
    std::lock_guard lock(m_);
    if (plan_.what != "screen" || plan.what != "screen") return;
    if (screen_asks()) plan.source = plan_.source;  // the desktop asks itself; the source is ignored
    next_plan_ = std::move(plan);
    change_pending_ = true;
    wake_.notify_all();
}

Share::~Share()
{
    mirror(false, "", 0, 0);
    {
        std::lock_guard lock(m_);
        stop_ = true;
        wake_.notify_all();
    }
    thread_.join();
    av_frame_free(&newest_);
}

void Share::mirror(bool on, const std::string& key, int w, int h)
{
    std::unique_ptr<Film> old;
    std::lock_guard lock(mirror_m_);
    mirror_w_ = w;
    mirror_h_ = h;
    if (!on) {
        old = std::move(mirror_);
        mirror_scaler_.reset();
    }
    else if (mirror_) mirror_->size(w, h);
    else mirror_ = std::make_unique<Film>(key, w, h, [this] {
        mirror_poked_ = true;
        poke();
    });
}

// With mirror_m_ held. Thirty a second are enough for oneself, and one that nobody can show yet is not even made: what it takes to make
// it small is taken from the graphics card that draws the window.
void Share::show_self(const AVFrame* f)
{
    if (!mirror_->wants()) {
        mirror_late_ = kUnseen;
        return;
    }
    if (now_us() - mirror_at_ < kSelfApart) {
        mirror_late_ = kTooSoon;
        return;
    }
    mirror_late_ = kInTime;
    mirror_at_ = now_us();
    if (!f->hw_frames_ctx) return mirror_->offer(f, 0);
    AVFrame *here = av_frame_alloc(), *small = nullptr;
    // Small already when it leaves the card.
    if (!mirror_scaler_ || !mirror_scaler_->fits(f)) mirror_scaler_ = open_card_scaler(f);
    int w, h;
    fit(f->width, f->height, mirror_w_, mirror_h_, w, h);
    if (mirror_scaler_) small = mirror_scaler_->make(f, w, h);
    if (fetch(small ? small : f, here)) mirror_->offer(here, 0);
    av_frame_free(&small);
    av_frame_free(&here);
}

void Share::poke()
{
    std::lock_guard lock(m_);
    wake_.notify_all();
}

void Share::want(int quality, double pixels)
{
    if (quality > 0 && quality_ == 0) key_ = true;
    quality_ = quality;
    pixels_ = pixels;
    poke();
}

void Share::set_rate(int bps)
{
    // Straight to a friend; Discord's own ceiling stays as its server sets it.
    rate_ = std::clamp(bps, 150000, kMostDirect);
}

bool Share::open_encoder(int w, int h, int fps, int most, const AVFrame* like)
{
    enc_.reset();
    if (!rate_) rate_ = std::min(most, 2500000);
    EncoderPlan p;
    p.w = w;
    p.h = h;
    p.fps = fps;
    p.rate = enc_rate_ = std::min<int>(rate_, most);
    p.card = like ? like->hw_frames_ctx : nullptr;
    enc_card_ = nullptr;
    Codec wanted = want_codec_;
    p.codec = wanted == bad_codec_ ? Codec::H264 : wanted;
    if (p.card && card_failed_ < 3 && now_us() >= card_again_) {
        enc_ = open_card_encoder(p);
        if (!enc_ && p.codec != Codec::H264) {
            bad_codec_ = p.codec;
            p.codec = Codec::H264;
            enc_ = open_card_encoder(p);
        }
        if (enc_) enc_card_ = p.card->data;
    }
    if (!enc_) {
        p.codec = Codec::H264;
        enc_ = open_soft_encoder(p);
    }
    opened_for_ = wanted;
    if (codec_.exchange(p.codec) != p.codec && coded_) coded_(p.codec);
    if (enc_) note("encoding %dx%d at %d kbit with %s for %d a second", w, h, p.rate / 1000, enc_->name(), fps);
    if (enc_ && told_encoder_ != enc_->name()) emit(Obj().s("on", "encoder").s("name", told_encoder_ = enc_->name()).b("card", enc_card_).done());
    return enc_ != nullptr;
}

// Another one is opened with the next picture. A card that fails gives way to the processor at once, and gets two more chances.
void Share::encoder_failed()
{
    note("the encoder %s failed", enc_->name());
    if (enc_card_) {
        ++card_failed_;
        card_again_ = now_us() + 10000000;
    }
    enc_.reset();
}

void Share::run()
{
    name_thread("av-share");
    bool over = false;
    std::string over_why;
    bool tell_renewed = false;
    std::atomic<bool> first{true};
    std::atomic<int> gen{0};
    // What a new source says before it takes over: a window in which nothing moves has only one picture to give.
    AVFrame* early = av_frame_alloc();
    bool early_over = false;
    std::string early_why;
    Plan plan;
    {
        std::lock_guard lock(m_);
        plan = plan_;
    }
    std::unique_ptr<Camera> source;
    auto make = [&](const Plan& cfg, int my, std::string& why) -> std::unique_ptr<Camera> {
        auto got = [&, my](AVFrame* f) {
            {
                std::lock_guard lock(m_);
                if (my > gen.load()) {
                    av_frame_unref(early);
                    av_frame_ref(early, f);
                    return;
                }
                if (my < gen.load()) return;
            }
            if (first.exchange(false)) began_();
            {
                std::lock_guard lock(mirror_m_);
                if (mirror_) show_self(f);
            }
            if (to_) to_->offer(f);
            std::lock_guard lock(m_);
            if (gen.load() != my) return;
            av_frame_unref(newest_);
            if (av_frame_ref(newest_, f) == 0) fresh_ = true;
            ++cost_offered_;
            int64_t gap = now_us() - std::exchange(offered_at_, now_us());
            if (gap < 500000) offered_apart_ = offered_apart_ ? offered_apart_ + (gap - offered_apart_) / 8 : gap;
            wake_.notify_all();
        };
        auto gone = [&, my](std::string reason) {
            std::lock_guard lock(m_);
            if (my > gen.load()) {
                early_over = true;
                early_why = std::move(reason);
                return;
            }
            if (my < gen.load()) return;
            over = true;
            over_why = std::move(reason);
            wake_.notify_all();
        };
        if (cfg.from) return open_feed(cfg.from, std::move(got));
        // Opening a portal may wait for the person to choose a window; the destructor waits with us then.
        if (cfg.what == "camera") return open_camera(cfg.device, cfg.w, cfg.h, cfg.fps, std::move(got), std::move(gone), why);
        return open_screen(cfg.source, std::max(cfg.fps, source_fps_), std::move(got), std::move(gone), why, [this] {
            std::lock_guard lock(m_);
            return stop_;
        });
    };
    {
        int my = ++gen;
        std::string why;
        source = make(plan, my, why);
        if (!source) {
            std::lock_guard lock(m_);
            if (!stop_) {
                over = true;
                over_why = std::move(why);
            }
        }
    }
    auto yuv = av_frame_alloc();
    AVFrame *src = av_frame_alloc(), *here = av_frame_alloc(), *small = nullptr;
    int w = 0, h = 0;
    // How long the steps take, for the notes.
    struct { int n = 0, offered = 0; int64_t since = now_us(), scale = 0, scale_most = 0, encode = 0, encode_most = 0; } cost;
    auto tell_cost = [&] {
        if (cost.n) note("%dx%d: %.0f pictures a second of %.0f, scaled in %.1f ms (at most %.1f), encoded in %.1f ms (at most %.1f)", w, h, cost.n * 1e6 / (now_us() - cost.since),
                         cost.offered * 1e6 / (now_us() - cost.since), cost.scale / 1e3 / cost.n, cost.scale_most / 1e3, cost.encode / 1e3 / cost.n, cost.encode_most / 1e3);
        cost = {};
    };
    int64_t step = 1000000 / plan.fps, next = now_us(), began = next, last_key = 0, last_sent = 0;
    int still = 0, settled = 0;  // times the same picture was sent, and how often that brought hardly anything
    std::unique_lock lock(m_);
    while (!stop_ && !over) {
        if (bool soon = mirror_late_ == kTooSoon; mirror_poked_.exchange(false) || (soon && now_us() - offered_at_ > kSelfApart)) {
            AVFrame* last = mirror_late_ != kInTime && newest_->width > 0 ? av_frame_clone(newest_) : nullptr;
            lock.unlock();
            {
                std::lock_guard mirror_lock(mirror_m_);
                if (mirror_) mirror_->flush();
                if (mirror_ && last) show_self(last);
                else if (!mirror_) mirror_late_ = kInTime;
            }
            av_frame_free(&last);
            lock.lock();
            continue;
        }
        if (std::exchange(change_pending_, false)) {
            Plan target = next_plan_;
            bool moved = target.source != plan.source;
            lock.unlock();
            if (!moved) {
                {
                    std::lock_guard l(m_);
                    plan_ = target;
                }
                plan = target;
                yield_.reset();
                step = 1000000 / plan.fps;
                last_key = 0;
                key_ = true;
                tell_renewed = true;
                lock.lock();
                continue;
            }
            std::string why;
            int candidate = gen.load() + 1;
            auto next_source = make(target, candidate, why);
            if (!next_source) {
                // The old source was never touched; it goes on and the person is told why not the new one.
                if (why.empty()) why = "The screen could not be captured.";
                if (renewed_) renewed_(why);
                lock.lock();
                av_frame_unref(early);
                early_over = false;
                continue;
            }
            AVFrame* seen = nullptr;
            {
                std::lock_guard l(m_);
                plan_ = target;
                gen.store(candidate);
                av_frame_unref(newest_);
                fresh_ = early->width > 0;
                if (fresh_) {
                    seen = av_frame_clone(early);
                    av_frame_move_ref(newest_, early);
                }
                if (early_over) {
                    over = true;
                    over_why = std::move(early_why);
                }
            }
            if (seen) {
                if (first.exchange(false)) began_();
                if (to_) to_->offer(seen);
                std::lock_guard mirror_lock(mirror_m_);
                if (mirror_) show_self(seen);
            }
            av_frame_free(&seen);
            source.reset();
            source = std::move(next_source);
            plan = target;
            yield_.reset();
            step = 1000000 / plan.fps;
            still = settled = 0;
            last_key = 0;
            next = now_us();
            key_ = true;
            tell_renewed = true;
            lock.lock();
            continue;
        }
        // New pictures are sent as they come. One that stays is repeated until that makes it no sharper, for a second at
        // most, then once a second, so that nobody takes the silence for a broken line.
        bool have = newest_->width > 0 && quality_ > 0;
        bool due = have && (fresh_ || key_ || (still < plan.fps && settled < 3) || now_us() - last_sent > 1000000);
        int64_t now = now_us();
        if (!due) {
            if (mirror_late_ == kTooSoon) wake_.wait_for(lock, std::chrono::milliseconds(30));
            else if (have) wake_.wait_for(lock, std::chrono::milliseconds(1000));
            else wake_.wait(lock);
            continue;
        }
        // One that comes a little early goes at once: the source keeps the pace too.
        if (now < next - (fresh_ ? step / 3 : 0)) {
            wake_.wait_for(lock, std::chrono::microseconds(next - now),
                           [&] { return stop_ || over || mirror_poked_ || change_pending_; });
            continue;
        }
        if (room_ && !room_()) {
            wake_.wait_for(lock, std::chrono::milliseconds(4), [&] { return stop_ || over || mirror_poked_ || change_pending_; });
            continue;
        }
        int64_t beat = plan.clear && yield_.level() ? step * (yield_.level() == 1 ? 3 : 6) / 2 : step;
        next = std::max(next + beat, now - beat);
        bool was_fresh = fresh_;
        int64_t apart = offered_apart_;
        cost.offered += std::exchange(cost_offered_, 0);
        still = was_fresh ? 0 : still + 1;
        if (was_fresh) settled = 0;
        fresh_ = false;
        av_frame_unref(src);
        if (av_frame_ref(src, newest_) < 0) break;
        lock.unlock();

        double shrink = 1;
        int box_w = plan.w > 0 ? plan.w : std::min(src->width, 3840);
        int box_h = plan.h > 0 ? plan.h : std::min(src->height, 2160);
        if (double p = pixels_; p > 0) {
            double k = std::sqrt(p / (double(box_w) * box_h));
            shrink = k > 0.75 ? 1 : k > 0.5 ? 0.75 : k > 0.3 ? 0.5 : 0.3;
        }
        if (quality_ <= 50) shrink = std::min(shrink, 0.5);
        // A picture that gives way in size keeps the bits of the one it stands for: that is what makes it finer.
        int nw, nh;
        fit(src->width, src->height, int(box_w * shrink), int(box_h * shrink), nw, nh);
        int most = plan.most ? plan.most : share_natural_rate(nw, nh, plan.fps);
        if (!plan.clear && yield_.level() && box_h * shrink > 400) shrink *= yield_.level() == 1 ? 0.75 : 0.5;
        fit(src->width, src->height, int(box_w * shrink), int(box_h * shrink), nw, nh);
        // Scaled where it lies; what the card cannot do is fetched and done here.
        int64_t before = now_us();
        av_frame_free(&small);
        if (src->hw_frames_ctx && !no_card_scaler_) {
            if (!card_scaler_ || !card_scaler_->fits(src)) card_scaler_ = open_card_scaler(src);
            if (card_scaler_) small = card_scaler_->make(src, nw, nh);
            else no_card_scaler_ = true;
        }
        // The processor steps in for a card only for a while.
        bool other_card = enc_card_ ? !small || small->hw_frames_ctx->data != enc_card_ : small && card_failed_ < 3 && now_us() >= card_again_ && card_again_;
        bool other_codec = want_codec_ != opened_for_ || (codec_ != Codec::H264 && codec_ == bad_codec_);
        if (nw != w || nh != h || !enc_ || other_card || other_codec) {
            w = nw;
            h = nh;
            if (!open_encoder(w, h, plan.fps, most, small)) {
                lock.lock();
                over = true;
                over_why = "There is no H.264 encoder on this computer.";
                break;
            }
            if (other_card) card_again_ = 0;
            av_frame_unref(yuv);
            yuv->format = enc_card_ ? int(AV_PIX_FMT_NV12) : enc_->format();
            yuv->width = w;
            yuv->height = h;
            yuv->colorspace = AVCOL_SPC_BT709;
            yuv->color_range = AVCOL_RANGE_MPEG;
            if (av_frame_get_buffer(yuv, 0) < 0) {
                lock.lock();
                over = true;
                over_why = "There is not enough memory.";
                break;
            }
            key_ = true;
        }
        // An encoder that takes the chosen pace for granted gets more for each picture when fewer come.
        double slow = enc_->by_time() ? 1 : std::clamp(double(std::max(apart, beat)) / double(step), 1.0, 4.0);
        if (int r = int(std::min<int>(rate_, most) * slow); std::abs(r - enc_rate_) > std::max(enc_rate_ / 20, 40000)) enc_->rate(enc_rate_ = r);
        const AVFrame* from = small ? small : src;
        AVFrame* give = enc_card_ ? small : yuv;
        if (enc_card_ || ((!from->hw_frames_ctx || fetch(from, here)) && av_frame_make_writable(yuv) == 0
                          && scaler_.scale(from->hw_frames_ctx ? here : from, yuv))) {
            int64_t at = now_us();
            bool key = key_ && at - last_key > 300000;
            if (key) {
                key_ = false;
                last_key = at;
            }
            last_sent = at;
            cost.scale += at - before;
            cost.scale_most = std::max(cost.scale_most, at - before);
            size_t size = 0;
            bool gave_key = false;
            bool good = enc_->encode(give, key, (at - began) / 1000, [&](const uint8_t* p, size_t n, bool is_key) {
                size += n;
                gave_key |= is_key;
                send_(p, n, is_key, at);
                if (std::exchange(tell_renewed, false) && renewed_) renewed_(std::string());
            });
            // An encoder leaves pictures out to keep its rate, this one too. When nothing moves no other would follow, and who
            // waits for it would see nothing.
            if (key && !gave_key) {
                key_ = true;
                last_key = 0;
            }
            ++cost.n;
            cost.encode += now_us() - at;
            cost.encode_most = std::max(cost.encode_most, now_us() - at);
            if (now_us() - cost.since > 10000000) tell_cost();
            if (was_fresh && yield_.add(enc_->coarse(), at, plan.fps)) say("%s gives way: %d", plan.clear ? "the pace" : "the size", yield_.level());
            settled = !was_fresh && size < size_t(std::min<int>(rate_, enc_rate_) / 8 / plan.fps / 10) ? settled + 1 : 0;
            if (!good) {
                encoder_failed();
                key_ = true;
            }
        }
        lock.lock();
    }
    bool told = over && !stop_;
    lock.unlock();
    tell_cost();
    source.reset();
    enc_.reset();
    av_frame_free(&yuv);
    av_frame_free(&src);
    av_frame_free(&here);
    av_frame_free(&small);
    card_scaler_.reset();
    av_frame_free(&early);
    if (told) ended_(over_why);
}
