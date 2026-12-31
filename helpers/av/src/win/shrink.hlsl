// Scales a captured picture once and turns it into NV12 (BT.709, limited range), as encoders take it.
// shrink.py compiles this into shrink_shaders.inc, which is checked in; nothing is compiled while Krew runs.
Texture2D<float4> from : register(t0);

// For each pixel along the way: the first that is read for it, and `reads` weights that make 1 together (shrink.cpp).
Buffer<float> weights : register(t1);

cbuffer Sizes : register(b0) {
    float2 size;  // of what is read, in pixels
    float reads;
    float rest;
};

float4 whole_vs(uint id : SV_VertexID) : SV_Position
{
    return float4(id == 1 ? 3 : -1, id == 2 ? -3 : 1, 0, 1);
}

// Light is added up, not its code, or fine bright lines would get darker. A square is near enough to that, a root undoes it
// exactly, and small graphics chips have to do this for every pixel that is read.
float4 across_ps(float4 at : SV_Position) : SV_Target
{
    int n = int(reads), row = int(at.x) * (n + 1), first = int(weights[row]), most = int(size.x) - 1;
    float3 sum = 0;
    [loop] for (int i = 0; i < n; ++i) {
        float3 c = from.Load(int3(clamp(first + i, 0, most), at.y, 0)).rgb;
        sum += c * c * weights[row + 1 + i];
    }
    return float4(sum, 1);
}

float4 down_ps(float4 at : SV_Position) : SV_Target
{
    int n = int(reads), row = int(at.y) * (n + 1), first = int(weights[row]), most = int(size.y) - 1;
    float3 sum = 0;
    [loop] for (int i = 0; i < n; ++i) sum += from.Load(int3(at.x, clamp(first + i, 0, most), 0)).rgb * weights[row + 1 + i];
    return float4(sqrt(saturate(sum)), 1);
}

float y_ps(float4 at : SV_Position) : SV_Target
{
    return (16 + 219 * dot(from.Load(int3(at.xy, 0)).rgb, float3(0.2126, 0.7152, 0.0722))) / 255;
}

// A colour stands between two rows and on the left one of two columns.
float2 uv_ps(float4 at : SV_Position) : SV_Target
{
    int2 p = int2(at.xy) * 2, most = int2(size) - 1;
    float3 c = 0;
    [unroll] for (int y = 0; y < 2; ++y)
        c += from.Load(int3(clamp(p + int2(-1, y), 0, most), 0)).rgb + 2 * from.Load(int3(min(p + int2(0, y), most), 0)).rgb
            + from.Load(int3(min(p + int2(1, y), most), 0)).rgb;
    c /= 8;
    float l = dot(c, float3(0.2126, 0.7152, 0.0722));
    return (128 + 224 * float2((c.b - l) / 1.8556, (c.r - l) / 1.5748)) / 255;
}
