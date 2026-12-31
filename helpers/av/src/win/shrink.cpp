#include "shrink.hpp"

#include <dxgi.h>

#include <algorithm>
#include <cmath>
#include <vector>

#include "../card.hpp"
#include "../encoder.hpp"
#include "../util.hpp"
#include "shrink_shaders.inc"

extern "C" {
#include <libavutil/frame.h>
#include <libavutil/hwcontext.h>
#include <libavutil/hwcontext_d3d11va.h>
}

namespace {

const IID kIidDxgiDevice = {0x54ec77fa, 0x1377, 0x44e6, {0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c}};
const IID kIidMultithread = {0x9b7e4e00, 0x342c, 0x4106, {0xa1, 0x9f, 0x4f, 0x27, 0x04, 0xf6, 0x89, 0xf0}};

// FFmpeg's own pool: it takes a texture back once nobody uses it.
bool make_frames(AVBufferRef* card, AVBufferRef*& frames, int format, int w, int h)
{
    av_buffer_unref(&frames);
    frames = av_hwframe_ctx_alloc(card);
    if (!frames) return false;
    auto c = reinterpret_cast<AVHWFramesContext*>(frames->data);
    c->format = AV_PIX_FMT_D3D11;
    c->sw_format = AVPixelFormat(format);
    c->width = w;
    c->height = h;
    c->initial_pool_size = 0;
    static_cast<AVD3D11VAFramesContext*>(c->hwctx)->BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    if (av_hwframe_ctx_init(frames) >= 0) return true;
    av_buffer_unref(&frames);
    return false;
}

// Lanczos over three lobes, as wide as the step is, from `from` pixels to `to`: for each the first that is read, then its weights.
std::vector<float> weights_for(int from, int to, int& reads)
{
    const double step = double(from) / to, wide = std::max(step, 1.0);
    reads = int(std::ceil(6 * wide)) + 1;
    std::vector<float> out;
    out.reserve(size_t(to) * size_t(reads + 1));
    std::vector<double> w(size_t(reads), 0.0);
    for (int i = 0; i < to; ++i) {
        const double center = (i + 0.5) * step;
        const int first = int(std::ceil(center - 3 * wide - 0.5));
        double all = 0;
        for (int k = 0; k < reads; ++k) {
            double x = std::abs(first + k + 0.5 - center) / wide;
            w[size_t(k)] = x < 1e-6 ? 1 : x >= 3 ? 0 : 3 * std::sin(M_PI * x) * std::sin(M_PI * x / 3) / (M_PI * M_PI * x * x);
            all += w[size_t(k)];
        }
        out.push_back(float(first));
        for (double v : w) out.push_back(float(v / all));
    }
    return out;
}

class Shrink final : public CardScaler {
  public:
    ~Shrink() override
    {
        av_buffer_unref(&frames_);
        av_buffer_unref(&card_);
    }
    bool open(const AVFrame* like);
    bool fits(const AVFrame* from) const override
    {
        return from->hw_frames_ctx && reinterpret_cast<AVHWFramesContext*>(from->hw_frames_ctx->data)->device_ref->data == card_->data;
    }
    AVFrame* make(const AVFrame* from, int w, int h) override;

  private:
    // The weights of one way, from so many pixels to so many.
    struct Way {
        Com<ID3D11ShaderResourceView> read;
        int from = 0, to = 0, reads = 0;
    };
    struct Paper {
        Com<ID3D11Texture2D> texture;
        Com<ID3D11ShaderResourceView> read;
        Com<ID3D11RenderTargetView> draw;
        int w = 0, h = 0;
    };
    // Several draw on one device from threads of their own; what one sets up must stand until it has drawn.
    struct Turn {
        ID3D10Multithread* m;
        explicit Turn(ID3D10Multithread* many) : m(many) { m->Enter(); }
        ~Turn() { m->Leave(); }
    };
    bool way(Way& y, int from, int to);
    bool paper(Paper& p, int w, int h, DXGI_FORMAT format);
    void pass(ID3D11PixelShader* shader, ID3D11ShaderResourceView* from, ID3D11RenderTargetView* to, int w, int h, const float (&sizes)[4]);
    Com<ID3D11Device> device_;
    Com<ID3D11DeviceContext> context_;
    Com<ID3D10Multithread> many_;
    Com<ID3D11VertexShader> whole_;
    Com<ID3D11PixelShader> across_, down_, y_, uv_;
    Com<ID3D11Buffer> sizes_;
    Way across_way_, down_way_;
    Paper half_, small_;
    AVBufferRef* card_ = nullptr;
    AVBufferRef* frames_ = nullptr;
    int w_ = 0, h_ = 0;
};

bool Shrink::open(const AVFrame* like)
{
    if (!like->hw_frames_ctx || like->format != AV_PIX_FMT_D3D11) return false;
    card_ = av_buffer_ref(reinterpret_cast<AVHWFramesContext*>(like->hw_frames_ctx->data)->device_ref);
    if (!card_) return false;
    auto d = static_cast<AVD3D11VADeviceContext*>(reinterpret_cast<AVHWDeviceContext*>(card_->data)->hwctx);
    UINT can = 0;
    if (FAILED(d->device->CheckFormatSupport(DXGI_FORMAT_NV12, &can)) || !(can & D3D11_FORMAT_SUPPORT_RENDER_TARGET)) return false;
    d->device->AddRef();
    *device_.out() = d->device;
    d->device_context->AddRef();
    *context_.out() = d->device_context;
    if (FAILED(context_->QueryInterface(kIidMultithread, many_.out_void()))) return false;
    D3D11_BUFFER_DESC b{};
    b.ByteWidth = 16;
    b.Usage = D3D11_USAGE_DEFAULT;
    b.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
    auto pixel = [&](const auto& code, Com<ID3D11PixelShader>& s) { return SUCCEEDED(device_->CreatePixelShader(code, sizeof code, nullptr, s.out())); };
    return SUCCEEDED(device_->CreateVertexShader(k_whole_vs, sizeof k_whole_vs, nullptr, whole_.out())) && pixel(k_across_ps, across_)
        && pixel(k_down_ps, down_) && pixel(k_y_ps, y_) && pixel(k_uv_ps, uv_) && SUCCEEDED(device_->CreateBuffer(&b, nullptr, sizes_.out()));
}

bool Shrink::way(Way& y, int from, int to)
{
    if (y.read && y.from == from && y.to == to) return true;
    y = Way();
    auto all = weights_for(from, to, y.reads);
    D3D11_BUFFER_DESC b{};
    b.ByteWidth = UINT(all.size() * sizeof(float));
    b.Usage = D3D11_USAGE_IMMUTABLE;
    b.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    D3D11_SUBRESOURCE_DATA is{all.data(), 0, 0};
    Com<ID3D11Buffer> buffer;
    D3D11_SHADER_RESOURCE_VIEW_DESC v{};
    v.Format = DXGI_FORMAT_R32_FLOAT;
    v.ViewDimension = D3D11_SRV_DIMENSION_BUFFER;
    v.Buffer.NumElements = UINT(all.size());
    if (FAILED(device_->CreateBuffer(&b, &is, buffer.out())) || FAILED(device_->CreateShaderResourceView(buffer.get(), &v, y.read.out()))) return false;
    y.from = from;
    y.to = to;
    return true;
}

bool Shrink::paper(Paper& p, int w, int h, DXGI_FORMAT format)
{
    if (p.texture && p.w == w && p.h == h) return true;
    p = Paper();
    D3D11_TEXTURE2D_DESC d{};
    d.Width = UINT(w);
    d.Height = UINT(h);
    d.MipLevels = d.ArraySize = 1;
    d.Format = format;
    d.SampleDesc.Count = 1;
    d.BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET;
    if (FAILED(device_->CreateTexture2D(&d, nullptr, p.texture.out())) || FAILED(device_->CreateShaderResourceView(p.texture.get(), nullptr, p.read.out()))
        || FAILED(device_->CreateRenderTargetView(p.texture.get(), nullptr, p.draw.out()))) {
        p = Paper();
        return false;
    }
    p.w = w;
    p.h = h;
    return true;
}

void Shrink::pass(ID3D11PixelShader* shader, ID3D11ShaderResourceView* from, ID3D11RenderTargetView* to, int w, int h, const float (&sizes)[4])
{
    auto c = context_.get();
    context_->UpdateSubresource(sizes_.get(), 0, nullptr, sizes, 0, 0);
    D3D11_VIEWPORT v{0, 0, float(w), float(h), 0, 1};
    ID3D11ShaderResourceView* none = nullptr;
    ID3D11Buffer* b = sizes_.get();
    c->OMSetRenderTargets(1, &to, nullptr);
    c->RSSetViewports(1, &v);
    c->PSSetShader(shader, nullptr, 0);
    c->PSSetConstantBuffers(0, 1, &b);
    c->PSSetShaderResources(0, 1, &from);
    c->Draw(3, 0);
    c->PSSetShaderResources(0, 1, &none);
}

AVFrame* Shrink::make(const AVFrame* from, int w, int h)
{
    int from_w = from->width, from_h = from->height;
    if (!frames_ || w != w_ || h != h_) {
        if (!make_frames(card_, frames_, AV_PIX_FMT_NV12, w, h)) return nullptr;
        w_ = w;
        h_ = h;
    }
    AVFrame* f = av_frame_alloc();
    if (!f || av_hwframe_get_buffer(frames_, f, 0) < 0) {
        av_frame_free(&f);
        return nullptr;
    }
    auto target = reinterpret_cast<ID3D11Texture2D*>(f->data[0]);
    D3D11_RENDER_TARGET_VIEW_DESC d{};
    d.ViewDimension = D3D11_RTV_DIMENSION_TEXTURE2D;
    d.Format = DXGI_FORMAT_R8_UNORM;
    Com<ID3D11RenderTargetView> y, uv;
    Com<ID3D11ShaderResourceView> source;
    HRESULT hr = device_->CreateRenderTargetView(target, &d, y.out());
    d.Format = DXGI_FORMAT_R8G8_UNORM;
    if (SUCCEEDED(hr)) hr = device_->CreateRenderTargetView(target, &d, uv.out());
    if (SUCCEEDED(hr)) hr = device_->CreateShaderResourceView(reinterpret_cast<ID3D11Texture2D*>(from->data[0]), nullptr, source.out());
    bool scaled = from_w != w || from_h != h;
    if (FAILED(hr) || (scaled && (!way(across_way_, from_w, w) || !way(down_way_, from_h, h) || !paper(half_, w, from_h, DXGI_FORMAT_R16G16B16A16_FLOAT) || !paper(small_, w, h, DXGI_FORMAT_R16G16B16A16_UNORM)))) {
        av_frame_free(&f);
        return nullptr;
    }
    {
        Turn turn(many_.get());
        auto c = context_.get();
        c->IASetInputLayout(nullptr);
        c->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        c->VSSetShader(whole_.get(), nullptr, 0);
        if (scaled) {
            auto weigh = [&](Way& y) { auto r = y.read.get(); c->PSSetShaderResources(1, 1, &r); };
            weigh(across_way_);
            pass(across_.get(), source.get(), half_.draw.get(), w, from_h, {float(from_w), float(from_h), float(across_way_.reads), 0});
            weigh(down_way_);
            pass(down_.get(), half_.read.get(), small_.draw.get(), w, h, {float(w), float(from_h), float(down_way_.reads), 0});
        }
        auto whole = scaled ? small_.read.get() : source.get();
        pass(y_.get(), whole, y.get(), w, h, {float(w), float(h), 1, 1});
        pass(uv_.get(), whole, uv.get(), w / 2, h / 2, {float(w), float(h), 1, 1});
        ID3D11RenderTargetView* none = nullptr;
        c->OMSetRenderTargets(1, &none, nullptr);
        c->Flush();
    }
    f->colorspace = AVCOL_SPC_BT709;
    f->color_primaries = AVCOL_PRI_BT709;
    f->color_trc = AVCOL_TRC_BT709;
    f->color_range = AVCOL_RANGE_MPEG;
    return f;
}

} // namespace

std::unique_ptr<CardScaler> open_card_scaler(const AVFrame* like)
{
    auto s = std::make_unique<Shrink>();
    return s->open(like) ? std::move(s) : nullptr;
}

void CardPool::close()
{
    av_buffer_unref(&frames_);
    av_buffer_unref(&card_);
    context_.reset();
    w_ = h_ = 0;
}

bool CardPool::open(ID3D11Device* device, ID3D11DeviceContext* context)
{
    close();
    // Encoders use the same device from threads of their own.
    Com<ID3D10Multithread> many;
    if (FAILED(context->QueryInterface(kIidMultithread, many.out_void()))) return false;
    many->SetMultithreadProtected(TRUE);
    card_ = av_hwdevice_ctx_alloc(AV_HWDEVICE_TYPE_D3D11VA);
    if (!card_) return false;
    device->AddRef();
    static_cast<AVD3D11VADeviceContext*>(reinterpret_cast<AVHWDeviceContext*>(card_->data)->hwctx)->device = device;
    if (av_hwdevice_ctx_init(card_) < 0) {
        close();
        return false;
    }
    // A game fills the card's queue. What we ask for takes a fraction of a millisecond, but it must not wait behind whole frames of it.
    Com<IDXGIDevice> dxgi;
    if (SUCCEEDED(device->QueryInterface(kIidDxgiDevice, dxgi.out_void()))) say("card: priority %s", SUCCEEDED(dxgi->SetGPUThreadPriority(7)) ? "raised" : "as it was");
    context->AddRef();
    *context_.out() = context;
    return true;
}

AVFrame* CardPool::take(ID3D11Texture2D* texture, int w, int h)
{
    if (!card_) return nullptr;
    if (!frames_ || w != w_ || h != h_) {
        if (!make_frames(card_, frames_, AV_PIX_FMT_BGRA, w, h)) return nullptr;
        w_ = w;
        h_ = h;
    }
    AVFrame* f = av_frame_alloc();
    if (!f || av_hwframe_get_buffer(frames_, f, 0) < 0) {
        av_frame_free(&f);
        return nullptr;
    }
    D3D11_BOX box{0, 0, 0, UINT(w), UINT(h), 1};
    context_->CopySubresourceRegion(reinterpret_cast<ID3D11Texture2D*>(f->data[0]), 0, 0, 0, 0, texture, 0, &box);
    f->color_range = AVCOL_RANGE_JPEG;
    return f;
}

// Tries them on a small picture; what a card says it can and what its driver does are not always the same.
std::vector<Codec> card_look()
{
    std::vector<Codec> out;
    auto dll = LoadLibraryW(L"d3d11.dll");
    auto make = dll ? reinterpret_cast<PFN_D3D11_CREATE_DEVICE>(reinterpret_cast<void*>(GetProcAddress(dll, "D3D11CreateDevice"))) : nullptr;
    Com<ID3D11Device> device;
    Com<ID3D11DeviceContext> context;
    if (!make || FAILED(make(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, nullptr, 0, D3D11_SDK_VERSION, device.out(), nullptr, context.out()))) return out;
    D3D11_TEXTURE2D_DESC d{};
    d.Width = 640;
    d.Height = 360;
    d.MipLevels = d.ArraySize = d.SampleDesc.Count = 1;
    d.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    Com<ID3D11Texture2D> texture;
    CardPool pool;
    if (FAILED(device->CreateTexture2D(&d, nullptr, texture.out())) || !pool.open(device.get(), context.get())) return out;
    AVFrame *whole = pool.take(texture.get(), 640, 360), *small = nullptr;
    if (auto scaler = whole ? open_card_scaler(whole) : nullptr) small = scaler->make(whole, 640, 360);
    for (Codec c : {Codec::AV1, Codec::H265}) {
        if (!small) break;
        EncoderPlan p;
        p.codec = c;
        p.w = 640;
        p.h = 360;
        p.card = small->hw_frames_ctx;
        auto e = open_card_encoder(p);
        size_t size = 0;
        for (int i = 0; e && i < 3 && !size; ++i)
            if (!e->encode(small, i == 0, i * 33, [&](const uint8_t*, size_t n, bool) { size += n; })) break;
        if (size) out.push_back(c);
    }
    av_frame_free(&small);
    av_frame_free(&whole);
    return out;
}
