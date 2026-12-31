// Pictures of a call: decoding other people's, and capturing and encoding our own.
#pragma once
#include <atomic>
#include <condition_variable>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>

#include "card.hpp"
#include "encoder.hpp"
#include "film.hpp"
#include "rtp.hpp"
#include "scale.hpp"

struct AVCodecContext;
struct Json;

bool can_decode(Codec codec);
void close_codec(AVCodecContext*);
// Only decoders from a short list, set up without surprises. Null if there is none.
AVCodecContext* open_decoder(int id, const void* parameters, bool live);

class Watcher {
  public:
    // `bad` asks for a new key frame, `sized` tells the real size. Both on the watcher's own thread.
    Watcher(std::string key, int w, int h, std::function<void()> bad, std::function<void(int, int)> sized);
    ~Watcher();
    void size(int w, int h) { film_.size(w, h); }
    void frame(Codec codec, Frame frame);

  private:
    void run();
    std::mutex m_;
    std::condition_variable wake_;
    std::deque<std::pair<Codec, Frame>> queue_;
    size_t bytes_ = 0;
    bool stop_ = false, poked_ = false, broken_ = false;
    std::function<void()> bad_;
    std::function<void(int, int)> sized_;
    Film film_;
    std::thread thread_;
};

// Where our own pictures come from. The pictures are handed to `got` on the source's own thread.
class Camera {
  public:
    using Got = std::function<void(AVFrame*)>;   // takes a reference if it wants to keep it; may lie on a graphics card (card.hpp)
    using Gone = std::function<void(std::string why)>;
    virtual ~Camera() = default;
};

// Null, with `why` in plain words, if it cannot be opened.
std::unique_ptr<Camera> open_camera(const std::string& device, int w, int h, int fps, Camera::Got got, Camera::Gone gone, std::string& why);
// `source` is one of the ids of screen_items(): "m:<number>" or "w:<number>" on Windows, ignored on Linux.
std::unique_ptr<Camera> open_screen(const std::string& source, int fps, Camera::Got got, Camera::Gone gone, std::string& why, std::function<bool()> stopped);
std::unique_ptr<Camera> open_pattern(int w, int h, int fps, Camera::Got got, Camera::Gone gone);  // for tests
struct CameraName {
    std::string id, name;
};
std::vector<CameraName> cameras();

// The pictures of one source for whoever else wants them, so that a screen is captured once however
// many encoders look at it.
class Feed {
  public:
    Feed();
    ~Feed();
    Feed(const Feed&) = delete;
    void offer(AVFrame* f);
    // From now on until leave(), beginning with the last picture there was.
    int join(Camera::Got got);
    void leave(int number);
    void size(int& w, int& h) const;

  private:
    mutable std::mutex m_;
    std::map<int, Camera::Got> got_;
    int next_ = 1;
    AVFrame* last_;
};
std::unique_ptr<Camera> open_feed(std::shared_ptr<Feed> feed, Camera::Got got);

// One thing that can be shared, as the panel lists it.
struct ScreenItem {
    std::string id, kind, name, app;  // id "m:<number>" or "w:<number>"; kind "screen" or "window"
    int w = 0, h = 0;
};
// Whether the system asks itself (the portal on Linux); the list is empty then.
bool screen_asks();
// The screens, left to right, then the windows, those used last first; at most 24 together. With
// KREW_AV_TEST only the windows named by KREW_AV_TEST_WINDOW, and no screen.
std::vector<ScreenItem> screen_items();
// Notes that a source was chosen, so that its window comes first next time.
void screen_used(const std::string& id);
// The size of a source that is in the list now; false when it is not there.
bool screen_size(const std::string& id, int& w, int& h);
// A picture of `item` now for the panel, as BGR0 in a frame the caller frees; null if it cannot be had.
// Not much larger than `box_w` x `box_h`: two dozen whole windows would take hundreds of megabytes.
// On Windows it runs on a thread of its own, so that nothing waits for another program's window.
AVFrame* screen_picture(const ScreenItem& item, int box_w, int box_h);
// The `screens` command: the list and its small live pictures, until told off or five minutes pass.
void screens_command(const Json& c);
void screens_stop();

// What gives way when the line has too few bits for what moves: 0 nothing, 2 the most. Follows how coarse the encoder had to be.
class Yield {
  public:
    // One picture of something that moves, `coarse` as Encoder::coarse says. True when the level changed.
    bool add(int coarse, int64_t at_us, int fps);
    int level() const { return level_; }
    void reset() { *this = Yield(); }

  private:
    int level_ = 0;
    double mean_ = -1;
    int64_t since_ = 0, rose_ = 0, wait_ = 4000000;
};

// Encodes a source to H264 for one call.
class Share {
  public:
    struct Plan {
        std::string what, device, source;  // "camera" or "screen"; source from screen_items()
        int w = 1280, h = 720, fps = 30;   // w 0: as large as the source, at most 3840x2160, even
        bool sound = false;
        bool clear = false;                // when bits are short pictures are left out; otherwise they get smaller
        // For a second encoder of the same screen: `from` instead of a source, with a rate of its own.
        // The first gives its pictures `to` that feed, taken at least `source_fps` times a second.
        std::shared_ptr<Feed> from, to;
        int most = 0, source_fps = 0;
    };
    using Send = std::function<void(const uint8_t* data, size_t size, bool key, int64_t at_us)>;
    using Coded = std::function<void(Codec)>;
    // `began` is called with the first picture of the source, whether or not anybody looks; `ended`
    // at most once, when the source stops of itself or never started. `renewed` is called after the
    // first picture of a changed source has been sent (why empty), or when a change could not be
    // made (why says why; the old source keeps running). No picture is encoded while `room` says that
    // too much waits to go out: leaving one out is better than throwing it away when others build on it.
    Share(Plan plan, Send send, std::function<void()> began, std::function<void(std::string)> ended,
          std::function<void(std::string)> renewed, std::function<bool()> room = {}, Coded coded = {});
    ~Share();
    Plan plan() const
    {
        std::lock_guard lock(m_);
        return plan_;
    }
    // A screen share can change its source or size without ending: a key frame at once, `began`
    // is not called again, and the picture's size may change.
    void change(Plan plan);
    void need_key() { key_ = true; poke(); }
    void want(int quality, double pixels);          // from the server: 0 pauses
    void set_rate(int bps);                         // target bitrate from congestion control
    int rate() const { return rate_; }
    // What the others can all take; H264 is always what is fallen back to. A key frame begins the new one.
    void set_codec(Codec c) { want_codec_ = c; poke(); }
    Codec codec() const { return codec_; }
    // Those who watch cannot make anything of the codec in use: H264 for the rest of this share.
    void codec_refused() { bad_codec_ = want_codec_.load(); poke(); }
    // Whether the person sees what they show, as a film of that name.
    void mirror(bool on, const std::string& key, int w, int h);

  private:
    void run();
    void poke();
    void show_self(const AVFrame* f);
    bool open_encoder(int w, int h, int fps, int most, const AVFrame* like);
    void encoder_failed();
    Plan plan_;
    Send send_;
    std::function<void()> began_;
    std::function<void(std::string)> ended_;
    std::function<void(std::string)> renewed_;
    std::function<bool()> room_;
    Coded coded_;  // before the first picture in another codec, on the same thread as `send`
    mutable std::mutex m_;
    std::condition_variable wake_;
    bool stop_ = false, change_pending_ = false;
    Plan next_plan_;
    AVFrame* newest_;
    bool fresh_ = false;
    int cost_offered_ = 0;  // pictures that came since the last one was taken
    // How far apart the source gives them: a game may run slower than was chosen. Not how far apart they are sent, for pauses of ours
    // must not make each picture larger.
    int64_t offered_at_ = 0, offered_apart_ = 0;
    std::mutex mirror_m_;  // never taken while holding m_
    std::unique_ptr<Film> mirror_;
    std::atomic<bool> mirror_poked_{false};
    enum Late { kInTime, kUnseen, kTooSoon };  // why the newest picture was not shown to ourselves: the last one is not looked at yet, or has just come
    std::atomic<Late> mirror_late_{kInTime};
    int64_t mirror_at_ = 0;  // with mirror_m_ held
    std::atomic<bool> key_{true};
    std::atomic<int> quality_{100};
    std::atomic<double> pixels_{0};
    std::atomic<int> rate_{0};
    std::shared_ptr<Feed> to_;
    int source_fps_ = 0;
    std::unique_ptr<Encoder> enc_;
    std::string told_encoder_;
    int enc_rate_ = 0;
    std::atomic<Codec> want_codec_{Codec::H264}, codec_{Codec::H264}, bad_codec_{Codec::None};
    Codec opened_for_ = Codec::H264;
    const void* enc_card_ = nullptr;  // the card's frames the encoder was opened for, null for one in memory
    Yield yield_;
    int card_failed_ = 0;
    int64_t card_again_ = 0;          // not before then
    Scaler scaler_;
    std::unique_ptr<CardScaler> card_scaler_, mirror_scaler_;  // the second with mirror_m_ held
    int mirror_w_ = 0, mirror_h_ = 0;
    bool no_card_scaler_ = false;
    std::thread thread_;
};
