#include "encoder.hpp"

#include <algorithm>
#include <cmath>
#include <thread>

extern "C" {
#include <libavcodec/avcodec.h>
#include <libavutil/hwcontext.h>
#include <libavutil/intreadwrite.h>
#include <libavutil/opt.h>
}

#if defined(__has_include) && __has_include(<wels/codec_api.h>)
#define HAVE_OPENH264_DIRECT 1
#include <wels/codec_api.h>
#else
#define HAVE_OPENH264_DIRECT 0
#endif

#include "util.hpp"

#ifdef _WIN32
#include <AMF/components/VideoEncoderAV1.h>
#include <AMF/components/VideoEncoderHEVC.h>
#include <AMF/components/VideoEncoderVCE.h>
#endif

namespace {

constexpr int kMostRate = 16000000;  // by Discord; kMostDirect is for straight to a friend

int threads_for(const EncoderPlan& p)
{
    int cores = std::max(2, int(std::thread::hardware_concurrency()));
    return p.w * p.h > 1000000 ? std::min(8, cores) : std::min(4, cores);
}

// Whatever FFmpeg drives: x264 where a system has it, or its own wrapper of OpenH264.
class Lib final : public Encoder {
  public:
    ~Lib() override
    {
        av_packet_free(&pkt_);
        avcodec_free_context(&c_);
    }

    static std::unique_ptr<Encoder> open(const char* name, const EncoderPlan& p)
    {
        auto codec = avcodec_find_encoder_by_name(name);
        if (!codec) return nullptr;
        auto e = std::make_unique<Lib>();
        e->name_ = name;
        e->pkt_ = av_packet_alloc();
        auto c = e->c_ = avcodec_alloc_context3(codec);
        if (!c || !e->pkt_) return nullptr;
        c->width = p.w;
        c->height = p.h;
        c->pix_fmt = AV_PIX_FMT_YUV420P;
        c->time_base = {1, 1000};
        c->framerate = {p.fps, 1};
        c->gop_size = p.fps * 60;
        c->max_b_frames = 0;
        c->thread_count = threads_for(p);
        c->colorspace = AVCOL_SPC_BT709;
        c->color_primaries = AVCOL_PRI_BT709;
        c->color_trc = AVCOL_TRC_BT709;
        c->color_range = AVCOL_RANGE_MPEG;
        e->rate(p.rate);
        AVDictionary* o = nullptr;
        if (std::string(name) == "libx264") {
            av_dict_set(&o, "preset", p.w * p.h * p.fps > 1280 * 720 * 45 ? "superfast" : "veryfast", 0);
            av_dict_set(&o, "tune", "zerolatency", 0);
            av_dict_set(&o, "profile", "baseline", 0);
            av_dict_set(&o, "forced-idr", "1", 0);
        }
        else {
            av_dict_set(&o, "rc_mode", "bitrate", 0);
            av_dict_set(&o, "allow_skip_frames", "1", 0);
        }
        int r = avcodec_open2(c, codec, &o);
        av_dict_free(&o);
        return r == 0 ? std::move(e) : nullptr;
    }

    bool encode(AVFrame* f, bool key, int64_t ms, const Out& out) override
    {
        f->pts = ms;
        f->pict_type = key ? AV_PICTURE_TYPE_I : AV_PICTURE_TYPE_NONE;
        if (avcodec_send_frame(c_, f) < 0) return false;
        while (avcodec_receive_packet(c_, pkt_) == 0) {
            out(pkt_->data, size_t(pkt_->size), pkt_->flags & AV_PKT_FLAG_KEY);
            av_packet_unref(pkt_);
        }
        return true;
    }

    void rate(int bps) override
    {
        c_->bit_rate = c_->rc_max_rate = bps;
        // About 200 ms of buffer, so that a key picture does not burst across the line.
        c_->rc_buffer_size = std::max(bps / 5, 30000);
    }

    int format() const override { return AV_PIX_FMT_YUV420P; }
    const char* name() const override { return name_.c_str(); }

  private:
    std::string name_;
    AVCodecContext* c_ = nullptr;
    AVPacket* pkt_ = nullptr;
};

// The graphics card's: NVIDIA's NVENC, AMD's AMF, or whatever Media Foundation finds. The pictures stay on the card.
class Card final : public Encoder {
  public:
    ~Card() override
    {
        av_packet_free(&pkt_);
        avcodec_free_context(&c_);
        av_buffer_unref(&frames_);
    }

    static std::unique_ptr<Encoder> open(const std::string& name, const EncoderPlan& p)
    {
        auto codec = avcodec_find_encoder_by_name(name.c_str());
        if (!codec) return nullptr;
        auto e = std::make_unique<Card>();
        e->name_ = name;
        e->codec_ = codec;
        e->plan_ = p;
        e->plan_.card = nullptr;
        e->frames_ = av_buffer_ref(p.card);
        e->pkt_ = av_packet_alloc();
        return e->frames_ && e->pkt_ && e->start(p.rate) ? std::move(e) : nullptr;
    }

    bool encode(AVFrame* f, bool key, int64_t ms, const Out& out) override
    {
        if (later_ && now_us() >= later_at_) {
            if (!start(std::exchange(later_, 0))) return false;
        }
        // For tests: every card's encoder breaks after so many pictures.
        static const int breaks = getenv("KREW_AV_TEST") && getenv("KREW_AV_CARD_BREAKS") ? atoi(getenv("KREW_AV_CARD_BREAKS")) : 0;
        if (breaks && ++count_ > breaks) return false;
        f->pts = ms;
        f->pict_type = key ? AV_PICTURE_TYPE_I : AV_PICTURE_TYPE_NONE;
        int r = avcodec_send_frame(c_, f);
        if (r < 0) {
            say("%s: sending a picture failed (%d)", name_.c_str(), r);
            return false;
        }
        while ((r = avcodec_receive_packet(c_, pkt_)) == 0) {
            silent_ = 0;
            size_t n = 0;
            auto q = av_packet_get_side_data(pkt_, AV_PKT_DATA_QUALITY_STATS, &n);
            coarse_ = q && n >= 4 ? int(AV_RL32(q)) / FF_QP2LAMBDA : -1;
            // AV1 counts to 255.
            if (plan_.codec == Codec::AV1 && coarse_ > 0) coarse_ /= 5;
            out(pkt_->data, size_t(pkt_->size), pkt_->flags & AV_PKT_FLAG_KEY);
            av_packet_unref(pkt_);
        }
        // A card that takes pictures and gives nothing is as broken as one that says so.
        return (r == AVERROR(EAGAIN) || r == AVERROR_EOF) && ++silent_ < 30;
    }

    void rate(int bps) override
    {
        if (name_.ends_with("_nvenc")) {
            set_rate(bps);  // taken over with the next picture
            return;
        }
        if (amd_rate(bps)) return;
        // The others only take it when they are opened, which costs a key picture: less at once, more in larger and rarer steps.
        int64_t now = now_us();
        if (bps < now_rate_ * 9 / 10) {
            later_ = bps;
            later_at_ = started_ + 500000;
        }
        else if (bps > now_rate_ * 5 / 4) {
            later_ = bps;
            later_at_ = std::max(now, started_ + 4000000);
        }
        else later_ = 0;
    }

    int format() const override { return AV_PIX_FMT_D3D11; }
    const char* name() const override { return name_.c_str(); }
    int coarse() override { return coarse_; }
    bool by_time() const override { return false; }

  private:
#ifdef _WIN32
    // AMD's encoder takes another rate while it runs, but FFmpeg has no way to say so. This is how its own context begins
    // (libavcodec/amfenc.h); the version is the one tools/release/windows-libs.sh builds, and another has to be looked at first.
    static_assert(LIBAVCODEC_VERSION_MAJOR == 63 && LIBAVCODEC_VERSION_MINOR == 24);
    struct Amd {
        const AVClass* about;
        AVBufferRef* device;
        amf::AMFComponent* encoder;
    };

    bool amd_rate(int bps)
    {
        if (!name_.ends_with("_amf") || !c_) return false;
        auto encoder = static_cast<Amd*>(c_->priv_data)->encoder;
        if (!encoder) return false;
        const wchar_t *aim = AMF_VIDEO_ENCODER_TARGET_BITRATE, *peak = AMF_VIDEO_ENCODER_PEAK_BITRATE, *room = AMF_VIDEO_ENCODER_VBV_BUFFER_SIZE;
        if (plan_.codec == Codec::H265) aim = AMF_VIDEO_ENCODER_HEVC_TARGET_BITRATE, peak = AMF_VIDEO_ENCODER_HEVC_PEAK_BITRATE, room = AMF_VIDEO_ENCODER_HEVC_VBV_BUFFER_SIZE;
        if (plan_.codec == Codec::AV1) aim = AMF_VIDEO_ENCODER_AV1_TARGET_BITRATE, peak = AMF_VIDEO_ENCODER_AV1_PEAK_BITRATE, room = AMF_VIDEO_ENCODER_AV1_VBV_BUFFER_SIZE;
        auto set = [&](const wchar_t* what, int64_t to) { return encoder->SetProperty(what, to) == AMF_OK; };
        // The peak is never under the aim, not even in between.
        bool good = bps > now_rate_ ? set(peak, bps) && set(aim, bps) : set(aim, bps) && set(peak, bps);
        if (!good) return false;  // opened anew then, as before
        set_rate(bps);
        set(room, c_->rc_buffer_size);
        later_ = 0;
        return true;
    }
#else
    bool amd_rate(int) { return false; }
#endif

    void set_rate(int bps)
    {
        c_->bit_rate = c_->rc_max_rate = now_rate_ = bps;
        c_->rc_buffer_size = std::max(bps / 5, 30000);
    }

    bool start(int bps)
    {
        avcodec_free_context(&c_);
        c_ = avcodec_alloc_context3(codec_);
        if (!c_) return false;
        c_->width = plan_.w;
        c_->height = plan_.h;
        c_->pix_fmt = AV_PIX_FMT_D3D11;
        c_->hw_frames_ctx = av_buffer_ref(frames_);
        c_->time_base = {1, 1000};
        c_->framerate = {plan_.fps, 1};
        c_->gop_size = plan_.fps * 60;
        c_->max_b_frames = 0;
        c_->colorspace = AVCOL_SPC_BT709;
        c_->color_primaries = AVCOL_PRI_BT709;
        c_->color_trc = AVCOL_TRC_BT709;
        c_->color_range = AVCOL_RANGE_MPEG;
        c_->flags |= AV_CODEC_FLAG_LOW_DELAY;
        set_rate(bps);
        started_ = now_us();
        AVDictionary* o = nullptr;
        auto set = [&](const char* k, const char* v) { av_dict_set(&o, k, v, 0); };
        if (plan_.codec == Codec::H264 && !name_.ends_with("_mf")) set("profile", "high");
        if (name_.ends_with("_nvenc")) {
            set("preset", "p4");
            set("tune", "ull");
            set("rc", "cbr");
            set("multipass", "fullres");
            set("zerolatency", "1");
            set("delay", "0");
            set("forced-idr", "1");
            set("spatial-aq", "1");
        }
        else if (name_.ends_with("_amf")) {
            set("usage", "lowlatency");
            set("quality", "quality");
            set("rc", "cbr");
            set("forced_idr", "1");
            set("header_insertion_mode", plan_.codec == Codec::AV1 ? "frame" : "idr");  // with every key picture; AV1 has another word for it
            set("filler_data", "0");
            set("vbaq", "1");
        }
        else {
            set("hw_encoding", "1");
            set("rate_control", "cbr");
            set("scenario", "display_remoting");
        }
        if (const char* more = getenv("KREW_AV_TEST") ? getenv("KREW_AV_ENCODER_OPTIONS") : nullptr) av_dict_parse_string(&o, more, "=", ":", 0);
        int r = avcodec_open2(c_, codec_, &o);
        av_dict_free(&o);
        if (r < 0) say("%s: not here (%d)", name_.c_str(), r);
        return r == 0;
    }

    std::string name_;
    const AVCodec* codec_ = nullptr;
    EncoderPlan plan_;
    AVBufferRef* frames_ = nullptr;
    AVCodecContext* c_ = nullptr;
    AVPacket* pkt_ = nullptr;
    int now_rate_ = 0, later_ = 0, silent_ = 0, coarse_ = -1, count_ = 0;
    int64_t started_ = 0, later_at_ = 0;
};

#if HAVE_OPENH264_DIRECT
// OpenH264 driven directly: FFmpeg's wrapper never changes the bitrate once it is open and leaves the
// time of each picture at zero, which breaks following the line.
class Wels final : public Encoder {
  public:
    ~Wels() override
    {
        if (!svc_) return;
        svc_->Uninitialize();
        WelsDestroySVCEncoder(svc_);
    }

    static std::unique_ptr<Encoder> open(const EncoderPlan& p)
    {
        auto e = std::make_unique<Wels>();
        if (WelsCreateSVCEncoder(&e->svc_) != 0 || !e->svc_) return nullptr;
        int quiet = WELS_LOG_QUIET;
        e->svc_->SetOption(ENCODER_OPTION_TRACE_LEVEL, &quiet);
        SEncParamExt param{};
        e->svc_->GetDefaultParams(&param);
        param.iUsageType = CAMERA_VIDEO_REAL_TIME;
        param.iPicWidth = p.w;
        param.iPicHeight = p.h;
        param.iTargetBitrate = p.rate;
        param.iMaxBitrate = most(p.rate);
        param.iRCMode = RC_TIMESTAMP_MODE;
        param.fMaxFrameRate = float(p.fps);
        param.iTemporalLayerNum = 1;
        param.iSpatialLayerNum = 1;
        param.iComplexityMode = p.w * p.h > 1000000 ? LOW_COMPLEXITY : MEDIUM_COMPLEXITY;
        param.uiIntraPeriod = unsigned(p.fps * 60);
        param.eSpsPpsIdStrategy = CONSTANT_ID;
        param.bPrefixNalAddingCtrl = false;
        param.iEntropyCodingModeFlag = 0;
        param.bEnableFrameSkip = true;
        param.bEnableDenoise = false;
        param.bEnableBackgroundDetection = true;
        param.bEnableAdaptiveQuant = true;
        param.bEnableLongTermReference = false;
        param.iLoopFilterDisableIdc = 0;
        param.iMultipleThreadIdc = static_cast<unsigned short>(threads_for(p));
        auto& l = param.sSpatialLayers[0];
        l.iVideoWidth = p.w;
        l.iVideoHeight = p.h;
        l.fFrameRate = float(p.fps);
        l.iSpatialBitrate = p.rate;
        l.iMaxSpatialBitrate = most(p.rate);
        l.uiProfileIdc = PRO_BASELINE;
        l.bColorDescriptionPresent = true;
        l.bFullRange = false;
        l.uiColorMatrix = AVCOL_SPC_BT709;
        l.uiColorPrimaries = AVCOL_PRI_BT709;
        l.uiTransferCharacteristics = AVCOL_TRC_BT709;
        l.bVideoSignalTypePresent = true;
        if (e->svc_->InitializeExt(&param) != cmResultSuccess) return nullptr;
        return e;
    }

    bool encode(AVFrame* f, bool key, int64_t ms, const Out& out) override
    {
        SSourcePicture sp{};
        sp.iColorFormat = videoFormatI420;
        sp.iPicWidth = f->width;
        sp.iPicHeight = f->height;
        sp.uiTimeStamp = ms;
        for (int i = 0; i < 3; ++i) {
            sp.iStride[i] = f->linesize[i];
            sp.pData[i] = f->data[i];
        }
        if (key) svc_->ForceIntraFrame(true);
        SFrameBSInfo info{};
        if (svc_->EncodeFrame(&sp, &info) != cmResultSuccess) return false;
        if (info.eFrameType == videoFrameTypeSkip) return true;
        bytes_.clear();
        for (int l = 0; l < info.iLayerNum; ++l) {
            size_t n = 0;
            for (int i = 0; i < info.sLayerInfo[l].iNalCount; ++i) n += size_t(info.sLayerInfo[l].pNalLengthInByte[i]);
            bytes_.insert(bytes_.end(), info.sLayerInfo[l].pBsBuf, info.sLayerInfo[l].pBsBuf + n);
        }
        if (!bytes_.empty()) out(bytes_.data(), bytes_.size(), info.eFrameType == videoFrameTypeIDR);
        return true;
    }

    void rate(int bps) override
    {
        // Only for all layers together the library takes it as one step; the one layer is told as well.
        for (auto layer : {SPATIAL_LAYER_ALL, SPATIAL_LAYER_0}) {
            SBitrateInfo m{layer, most(bps)}, t{layer, bps};
            svc_->SetOption(ENCODER_OPTION_MAX_BITRATE, &m);
            svc_->SetOption(ENCODER_OPTION_BITRATE, &t);
        }
    }

    int format() const override { return AV_PIX_FMT_YUV420P; }
    const char* name() const override { return "openh264"; }
    int coarse() override
    {
        SEncoderStatistics s{};
        return svc_->GetOption(ENCODER_OPTION_GET_STATISTICS, &s) == cmResultSuccess && s.uiAverageFrameQP ? int(s.uiAverageFrameQP) : -1;
    }

  private:
    static int most(int bps) { return int(std::min<int64_t>(int64_t(bps) * 115 / 100, kMostDirect)); }
    ISVCEncoder* svc_ = nullptr;
    Bytes bytes_;
};
#endif

} // namespace

std::unique_ptr<Encoder> open_card_encoder(const EncoderPlan& p)
{
    if (!p.card) return nullptr;
    const char* only = getenv("KREW_AV_TEST") ? getenv("KREW_AV_ENCODER") : nullptr;
    // The maker's own library first; Media Foundation reaches Intel's and Qualcomm's.
    for (const char* maker : {"nvenc", "amf", "mf"}) {
        std::string name = std::string(p.codec == Codec::H264 ? "h264_" : p.codec == Codec::H265 ? "hevc_" : "av1_") + maker;
        if (only && name != only) continue;
        if (auto e = Card::open(name, p)) return e;
    }
    return nullptr;
}

std::unique_ptr<Encoder> open_soft_encoder(const EncoderPlan& p)
{
    if (p.codec != Codec::H264) return nullptr;
    // KREW_AV_ENCODER names one for tests, as "openh264".
    const char* only = getenv("KREW_AV_TEST") ? getenv("KREW_AV_ENCODER") : nullptr;
    std::unique_ptr<Encoder> e;
    if (!only || std::string(only) == "libx264") e = Lib::open("libx264", p);
#if HAVE_OPENH264_DIRECT
    if (!e) e = Wels::open(p);
#endif
    if (!e) e = Lib::open("libopenh264", p);
    return e;
}

int share_natural_rate(int w, int h, int fps)
{
    // Measured (README.md, "How many bits"): 6 Mbit/s for 1280x720 at 30, where more begins to show less; twice the pictures cost 1.6 times that.
    double most = 6e6 * (double(std::max(1, w)) * double(std::max(1, h)) / (1280 * 720)) * std::pow(fps / 30.0, 0.7);
    return int(std::clamp(most, 300000.0, double(kMostRate)));
}
