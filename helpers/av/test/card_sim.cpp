// What sharing costs on one graphics card, without a screen, a call or a sound: card_sim CARD CODEC WxH FPS SECONDS [WORD...]
// CARD is a part of its name ("AMD"), CODEC one of h264, hevc, av1, soft. Words: open (without the helper's sandbox), two or
// three (encoders at once), swing (the line gives half every other second), low (the card's priority is left as it is).
// Beside it a window draws as Krew's does, on a device of its own; how long its pictures take is what a person feels.
#include "../src/card.hpp"
#include "../src/encoder.hpp"
#include "../src/sandbox.hpp"
#include "../src/scale.hpp"
#include "../src/util.hpp"
#include "../src/win/shrink.hpp"

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <memory>
#include <set>
#include <string>
#include <thread>
#include <vector>

#include <dxgi1_6.h>

extern "C" {
#include <libavutil/frame.h>
#include <libavutil/hwcontext.h>
}

namespace {

const IID kFactory1 = {0x770aae78, 0xf26f, 0x4dba, {0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87}};
const IID kDevice = {0x54ec77fa, 0x1377, 0x44e6, {0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c}};

struct Span {
    std::vector<double> all;
    void add(int64_t us) { all.push_back(double(us) / 1000); }
    std::string text()
    {
        if (all.empty()) return "nothing";
        std::sort(all.begin(), all.end());
        double sum = 0;
        for (double v : all) sum += v;
        char b[160];
        snprintf(b, sizeof b, "%.2f ms, 99 of 100 under %.2f, at most %.2f (%zu)", sum / double(all.size()), all[all.size() * 99 / 100], all.back(), all.size());
        return b;
    }
};

double cpu_seconds()
{
    FILETIME a, b, kernel, user;
    GetProcessTimes(GetCurrentProcess(), &a, &b, &kernel, &user);
    auto n = [](FILETIME f) { return double((uint64_t(f.dwHighDateTime) << 32) | f.dwLowDateTime) / 1e7; };
    return n(kernel) + n(user);
}

bool device_on(IDXGIAdapter1* card, Com<ID3D11Device>& d, Com<ID3D11DeviceContext>& c)
{
    const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    return SUCCEEDED(D3D11CreateDevice(card, D3D_DRIVER_TYPE_UNKNOWN, nullptr, 0, levels, 2, D3D11_SDK_VERSION, d.out(), nullptr, c.out()));
}

Com<ID3D11Texture2D> picture(ID3D11Device* d, int w, int h, int turn)
{
    // Large shapes that move and fine grain, about as hard as a game.
    std::vector<uint32_t> px(size_t(w) * size_t(h));
    uint32_t r = 2463534242u + uint32_t(turn);
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w; ++x) {
            r ^= r << 13, r ^= r >> 17, r ^= r << 5;
            uint32_t a = uint32_t((x + turn * 9) / 5 ^ (y + turn * 4) / 7) & 127, g = r & 31;
            px[size_t(y) * size_t(w) + size_t(x)] = 0xff000000u | (a + g) << 16 | ((a >> 1) + 40 + g) << 8 | (120 - (a >> 1) + g);
        }
    D3D11_TEXTURE2D_DESC t{};
    t.Width = UINT(w);
    t.Height = UINT(h);
    t.MipLevels = t.ArraySize = t.SampleDesc.Count = 1;
    t.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    t.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    D3D11_SUBRESOURCE_DATA s{px.data(), UINT(w) * 4, 0};
    Com<ID3D11Texture2D> out;
    d->CreateTexture2D(&t, &s, out.out());
    return out;
}

// A window's work: a picture of 1920x1080 brought to the card and drawn from there, then waited for.
void window(IDXGIAdapter1* card, std::atomic<bool>& stop, Span& took)
{
    Com<ID3D11Device> d;
    Com<ID3D11DeviceContext> c;
    if (!device_on(card, d, c)) return;
    const int w = 1920, h = 1080;
    std::vector<uint32_t> px(size_t(w) * h, 0xff203040u);
    D3D11_TEXTURE2D_DESC t{};
    t.Width = w;
    t.Height = h;
    t.MipLevels = t.ArraySize = t.SampleDesc.Count = 1;
    t.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    t.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
    Com<ID3D11Texture2D> from, to;
    d->CreateTexture2D(&t, nullptr, from.out());
    d->CreateTexture2D(&t, nullptr, to.out());
    Com<ID3D11RenderTargetView> v;
    if (!from || !to || FAILED(d->CreateRenderTargetView(to.get(), nullptr, v.out()))) return;
    D3D11_QUERY_DESC q{D3D11_QUERY_EVENT, 0};
    Com<ID3D11Query> done;
    d->CreateQuery(&q, done.out());
    int64_t next = now_us();
    while (!stop) {
        int64_t began = now_us();
        const float dark[4] = {0.05f, 0.02f, 0.02f, 1};
        c->ClearRenderTargetView(v.get(), dark);
        c->UpdateSubresource(from.get(), 0, nullptr, px.data(), w * 4, 0);
        c->CopyResource(to.get(), from.get());
        c->End(done.get());
        c->Flush();
        while (c->GetData(done.get(), nullptr, 0, 0) == S_FALSE && !stop) sleep_us(100);
        took.add(now_us() - began);
        next = std::max(next + 16667, now_us());
        sleep_us(next - now_us());
    }
}

} // namespace

int main(int argc, char** argv)
{
    if (argc < 6) return fprintf(stderr, "card_sim CARD CODEC WxH FPS SECONDS [open|two|three|swing|low]...\n"), 2;
    std::set<std::string> words(argv + 6, argv + argc);
    std::string want = argv[1], codec = argv[2];
    int w = 0, h = 0, fps = atoi(argv[4]), seconds = std::clamp(atoi(argv[5]), 1, 20);
    if (sscanf(argv[3], "%dx%d", &w, &h) != 2 || fps < 1) return 2;
    setvbuf(stdout, nullptr, _IONBF, 0);
    if (!words.contains("open")) sandbox();

    Com<IDXGIFactory1> factory;
    if (FAILED(CreateDXGIFactory1(kFactory1, factory.out_void()))) return 3;
    Com<IDXGIAdapter1> card;
    for (UINT i = 0;; ++i) {
        Com<IDXGIAdapter1> a;
        if (factory->EnumAdapters1(i, a.out()) != S_OK) break;
        DXGI_ADAPTER_DESC1 d{};
        a->GetDesc1(&d);
        char name[256];
        snprintf(name, sizeof name, "%ls", d.Description);
        if (!card && strstr(name, want.c_str())) {
            printf("card: %s\n", name);
            card = std::move(a);
        }
    }
    printf("%s\n", computer_told().c_str());
    if (!card) return printf("no card called %s\n", want.c_str()), 3;

    Com<ID3D11Device> d;
    Com<ID3D11DeviceContext> c;
    if (!device_on(card.get(), d, c)) return printf("no device\n"), 3;
    CardPool pool;
    if (!pool.open(d.get(), c.get())) return printf("pictures cannot stay on this card\n"), 3;
    Com<IDXGIDevice> dxgi;
    if (words.contains("low") && SUCCEEDED(d->QueryInterface(kDevice, dxgi.out_void()))) dxgi->SetGPUThreadPriority(0);
    std::vector<Com<ID3D11Texture2D>> source;
    for (int i = 0; i < 6; ++i) source.push_back(picture(d.get(), 2560, 1440, i));

    // Alone first.
    Span alone, beside;
    {
        std::atomic<bool> stop{false};
        std::thread t([&] { window(card.get(), stop, alone); });
        sleep_us(2000000);
        stop = true;
        t.join();
    }
    printf("window alone: %s\n", alone.text().c_str());

    // Before and after, for whoever wants to judge it: BGRA of 2560x1440, then NV12.
    if (const char* to = getenv("CARD_SIM_PICTURE")) {
        AVFrame *whole = pool.take(source[0].get(), 2560, 1440), *here = av_frame_alloc();
        auto scaler = open_card_scaler(whole);
        AVFrame* small = scaler ? scaler->make(whole, w, h) : nullptr;
        FILE* f = fopen(to, "wb");
        auto put = [&](const AVFrame* from, int row, int rows, int plane) {
            for (int y = 0; y < rows; ++y) fwrite(from->data[plane] + y * from->linesize[plane], 1, size_t(row), f);
        };
        if (!small || !f || !fetch(whole, here)) return printf("no picture was written\n"), 4;
        put(here, 2560 * 4, 1440, 0);
        if (!fetch(small, here)) return 4;
        put(here, w, h, 0);
        put(here, w, h / 2, 1);
        fclose(f);
        av_frame_free(&small);
        av_frame_free(&whole);
        av_frame_free(&here);
        return 0;
    }

    EncoderPlan p;
    p.codec = codec == "hevc" ? Codec::H265 : codec == "av1" ? Codec::AV1 : Codec::H264;
    p.w = w;
    p.h = h;
    p.fps = fps;
    p.rate = share_natural_rate(w, h, fps);
    int many = words.contains("three") ? 3 : words.contains("two") ? 2 : 1;
    struct One {
        std::unique_ptr<CardScaler> scaler;
        std::unique_ptr<Encoder> enc;
        AVFrame *yuv = nullptr, *here = nullptr;
        Scaler soft;
        size_t bytes[2] = {};      // while the line gives all, and half
        int64_t lasted[2] = {};
        int out = 0, count = 0, late = 0;
        Span scale, encode;
    };
    std::vector<std::unique_ptr<One>> all;
    for (int i = 0; i < many; ++i) all.push_back(std::make_unique<One>());

    std::atomic<bool> stop{false};
    std::thread beside_it([&] { window(card.get(), stop, beside); });
    AVFrame* first = pool.take(source[0].get(), 2560, 1440);  // makes the pool, before there are several
    if (!first) return printf("no picture on the card\n"), 4;
    av_frame_free(&first);
    double cpu = cpu_seconds();
    load_told();
    const int64_t began = now_us(), step = 1000000 / fps;
    std::atomic<int> bad{0};
    // As Krew does: everybody who sends a size of their own has an encoder and a thread.
    auto work = [&](One& o) {
        EncoderPlan mine = p;
        int64_t next = began;
        for (; now_us() - began < int64_t(seconds) * 1000000 && !bad; ++o.count) {
            int64_t at = now_us();
            AVFrame* whole = pool.take(source[size_t(o.count) % source.size()].get(), 2560, 1440);
            if (!o.scaler) o.scaler = open_card_scaler(whole);
            AVFrame* small = o.scaler ? o.scaler->make(whole, w, h) : nullptr;
            av_frame_free(&whole);
            if (!small) {
                printf("not scaled on the card\n");
                bad = 1;
                break;
            }
            AVFrame* give = small;
            if (codec == "soft") {
                if (!o.here) o.here = av_frame_alloc();
                if (!o.yuv) {
                    o.yuv = av_frame_alloc();
                    o.yuv->format = AV_PIX_FMT_YUV420P;
                    o.yuv->width = w;
                    o.yuv->height = h;
                    o.yuv->colorspace = AVCOL_SPC_BT709;
                    o.yuv->color_range = AVCOL_RANGE_MPEG;
                    av_frame_get_buffer(o.yuv, 0);
                }
                if (!fetch(small, o.here) || !o.soft.scale(o.here, o.yuv)) bad = 1;
                give = o.yuv;
            }
            int64_t scaled = now_us();
            o.scale.add(scaled - at);
            if (!o.enc) {
                mine.card = small->hw_frames_ctx;
                o.enc = codec == "soft" ? open_soft_encoder(mine) : open_card_encoder(mine);
                printf("%s opened in %.1f ms\n", o.enc ? o.enc->name() : "NOTHING", double(now_us() - scaled) / 1000);
                if (!o.enc) {
                    bad = 1;
                    av_frame_free(&small);
                    break;
                }
                scaled = now_us();
            }
            // Down and up again every second, as a line does that others use too.
            int half = words.contains("swing") ? int((scaled - began) / 1000000 % 2) : 0;
            int64_t took = now_us();
            if (o.count) o.enc->rate(half ? p.rate / 2 : p.rate);
            if (!o.enc->encode(give, o.count == 0, (scaled - began) / 1000, [&](const uint8_t*, size_t n, bool) { o.bytes[half] += n; ++o.out; })) {
                printf("BROKEN after %d pictures\n", o.count);
                bad = 1;
            }
            o.encode.add(now_us() - took);
            av_frame_free(&small);
            next += step;
            int64_t now = now_us();
            if (next > now) sleep_us(next - now);
            else ++o.late, next = now;
            o.lasted[half] += now_us() - at;
        }
    };
    std::vector<std::thread> threads;
    for (auto& x : all) threads.emplace_back([&, o = x.get()] { work(*o); });
    for (auto& t : threads) t.join();
    double took = double(now_us() - began) / 1e6;
    cpu = cpu_seconds() - cpu;
    stop = true;
    beside_it.join();
    printf("%.1f s, %.2f cores; %s\n", took, cpu / took, load_told().c_str());
    for (auto& x : all) {
        auto rate = [&](int i) { return x->lasted[i] ? double(x->bytes[i]) * 8 / double(x->lasted[i]) : 0.0; };
        printf("  %.1f pictures a second (%d late), %d came out\n  scale %s\n  encode %s\n  %.1f Mbit/s; %.1f while the line gives half\n", x->count / took, x->late, x->out,
               x->scale.text().c_str(), x->encode.text().c_str(), rate(0), rate(1));
    }
    printf("window beside it: %s\n", beside.text().c_str());
    for (auto& x : all) {
        x->enc.reset();
        x->scaler.reset();
        av_frame_free(&x->yuv);
        av_frame_free(&x->here);
    }
    return bad ? 5 : 0;
}
