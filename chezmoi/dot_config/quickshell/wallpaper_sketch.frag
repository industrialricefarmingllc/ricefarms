// Static half of the wallpaper drawing reveal.
//
// Bakes two scalars per pixel once per apply: the ink density (red) and the
// stroke order (green). The animated pass reconstructs the drawing from those
// two channels with a single texture fetch, so it never re-runs this work per
// frame.
//
// With skwd's prepared artifact (drawing.png + order.png from
// drawing-prep.sh) the density is the pack's continuous, anti-aliased ink map
// and the order is the per-pixel time from its strokes.bin, which draws the
// subject before the background. Without an artifact it falls back to XDoG
// ridge extraction with a fixed pen width and a noise order.
//
// On top of either, the page is finished with the e-ink paper pass from
// ~/.config/hypr/shaders/reading_mode.glsl: paper fibres, directional grain,
// ebook speckle, 4x4 Bayer dither and vignette. Its tone curve is not applied,
// because that would replace the drawing with a rendition of the photo.
//
// Compile after editing:
//   /usr/lib/qt6/bin/qsb --qt6 -o wallpaper_sketch.frag.qsb wallpaper_sketch.frag
#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 itemSize;
    vec2 screenSize;
    vec4 inkRect;
    float useArtifact;
};

layout(binding = 1) uniform sampler2D wallpaperTex;
layout(binding = 2) uniform sampler2D inkTex;
layout(binding = 3) uniform sampler2D orderTex;

float luma(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }

vec3 photo(vec2 uv) {
    return texture(wallpaperTex, clamp(uv, vec2(0.0), vec2(1.0))).rgb;
}

// ---- e-ink paper pass (ported, no tone curve) ----------------------------

float einkHash(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

float einkValueNoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(einkHash(i), einkHash(i + vec2(1.0, 0.0)), f.x),
               mix(einkHash(i + vec2(0.0, 1.0)), einkHash(i + vec2(1.0, 1.0)), f.x), f.y);
}

float getBayer(vec2 pos) {
    int x = int(mod(pos.x, 4.0));
    int y = int(mod(pos.y, 4.0));
    const mat4 bayer = mat4(
        0.0, 12.0,  3.0, 15.0,
        8.0,  4.0, 11.0,  7.0,
        2.0, 14.0,  1.0, 13.0,
        10.0,  6.0,  9.0,  5.0
    );
    return bayer[x][y] / 16.0;
}

float paperTexture(vec2 uv) {
    float n = 0.0;
    n += einkHash(uv * 0.3) * 0.6;
    n += einkHash(uv * 0.8) * 0.4;
    n += einkHash(uv * 2.5) * 0.3;
    n += einkHash(uv * 6.0) * 0.2;
    n += einkHash(uv * 15.0) * 0.1;
    return n / 1.6;
}

float directionalGrain(vec2 uv) {
    vec2 direction = vec2(0.7, 0.3);
    float grain = 0.0;
    grain += einkHash(uv * 3.0 + direction * 2.0) * 0.5;
    grain += einkHash(uv * 8.0 + direction * 5.0) * 0.3;
    return grain / 0.8;
}

float ebookPaper(vec2 px, float weight) {
    float mottle = einkValueNoise(px / 56.0) * 0.65 + einkValueNoise(px / 17.0) * 0.35;
    float clump = einkHash(floor(px / 3.0));
    float tooth = einkHash(px + 91.7);
    float n = (mottle - 0.5) * 0.040
            + (clump - 0.5) * 0.030
            + (tooth - 0.5) * 0.019;
    float fleck = step(0.996, einkHash(floor(px / 2.0) + 137.0));
    n -= fleck * 0.075;
    return n * weight;
}

float vignette(vec2 uv) {
    vec2 center = uv - 0.5;
    float dist = length(center);
    return 1.0 - smoothstep(0.4, 1.2, dist) * 0.15;
}

// Texture the page without changing its tone. `density` is the drawing's ink
// amount; the grain only perturbs the paper and the ink edges.
float page(float density, vec2 uv, vec2 px) {
    float gray = 1.0 - density;
    float srcLuma = gray;
    float midTone = smoothstep(0.22, 0.38, srcLuma) * (1.0 - smoothstep(0.88, 1.0, srcLuma));
    float toneWeight = 1.0 - 0.5 * midTone;
    float paperGrain = (paperTexture(px * 0.3) - 0.5) * 0.035;
    float dirGrain = (directionalGrain(px * 0.4) - 0.5) * 0.025;
    float bayerValue = getBayer(px);
    float textureMask = smoothstep(0.5, 0.95, gray) * toneWeight;
    gray += paperGrain * textureMask;
    gray += dirGrain * textureMask * 0.7;
    float pageWeight = mix(0.2, 1.0, smoothstep(0.55, 0.95, gray)) * toneWeight;
    gray += ebookPaper(px, pageWeight);
    gray += (bayerValue - 0.5) * 0.025 * textureMask;
    gray *= vignette(uv);
    return 1.0 - clamp(gray, 0.0, 1.0);
}

// ---- fallback line extraction -------------------------------------------

float gaussLuma(vec2 uv, float sigma) {
    float sum = 0.0;
    float weight = 0.0;
    for (int y = -2; y <= 2; y++) {
        for (int x = -2; x <= 2; x++) {
            float d2 = float(x * x + y * y);
            float w = exp(-d2 / (2.0 * sigma * sigma));
            sum += luma(photo(uv + vec2(float(x), float(y)) / itemSize)) * w;
            weight += w;
        }
    }
    return sum / weight;
}

float responseAt(vec2 uv) {
    float sigma = itemSize.y * 0.0007;
    float diff = gaussLuma(uv, sigma) - 0.97 * gaussLuma(uv, sigma * 1.6);
    float edge = diff >= 0.010 ? 1.0 : 1.0 + tanh(46.0 * (diff - 0.010));
    return clamp(1.0 - edge, 0.0, 1.0);
}

// skwd's stroke times are concentrated early: most ink (the subject) lands in
// the first third of the order map, and the background/hatching is the thin
// tail. Played straight, the drawing bursts and then has almost nothing left
// to show. Re-time the same order so the dense subject band gets a slower,
// steady share and the last third still has real content over the second half
// of the eight-second build. Monotonic, so the subject-first sequence is kept.
float drawingOrder(float o) {
    if (o >= 0.999)
        return 1.0;
    if (o <= 0.20)
        return o * 0.835;                        // 0.00 .. 0.167
    if (o <= 0.30)
        return 0.167 + (o - 0.20) * 2.83;         // 0.167 .. 0.45
    return 0.45 + (o - 0.30) * (0.55 / 0.70);     // 0.45 .. 1.00
}

float orderHash(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float orderNoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(orderHash(i), orderHash(i + vec2(1.0, 0.0)), f.x),
               mix(orderHash(i + vec2(0.0, 1.0)), orderHash(i + vec2(1.0, 1.0)), f.x), f.y);
}

void main() {
    vec2 uv = qt_TexCoord0;
    vec2 px = uv * screenSize;

    if (useArtifact > 0.5) {
        vec2 auv = inkRect.xy + uv * inkRect.zw;
        float density = texture(inkTex, auv).r;
        float order = drawingOrder(texture(orderTex, auv).r);
        fragColor = vec4(page(density, uv, px), order, 0.0, 1.0);
        return;
    }

    // Fallback: XDoG ridge with a fixed pen, so line weight does not follow
    // the wallpaper's own line weight.
    float g = luma(photo(uv));
    vec2 texel = 1.0 / itemSize;
    float gx = luma(photo(uv + vec2(texel.x, 0.0))) - luma(photo(uv - vec2(texel.x, 0.0)));
    float gy = luma(photo(uv + vec2(0.0, texel.y))) - luma(photo(uv - vec2(0.0, texel.y)));
    vec2 grad = vec2(gx, gy);
    float glen = length(grad);
    vec2 n = glen > 1e-5 ? grad / glen : vec2(1.0, 0.0);
    vec2 t = vec2(-n.y, n.x);
    vec2 o = n * texel;
    vec2 s = t * texel;
    float r0 = responseAt(uv);
    float rn = responseAt(uv + o);
    float rm = responseAt(uv - o);
    bool ridge = r0 >= rn && r0 >= rm && r0 > 0.20;
    float rt1 = responseAt(uv + s);
    float rt2 = responseAt(uv - s);
    float pen = ridge ? max(r0, max(rt1, rt2) * 0.85) : 0.0;
    float line = smoothstep(0.25, 0.50, pen);
    float tone = smoothstep(0.55, 0.95, 1.0 - g) * 0.12;
    float density = clamp(max(line, tone), 0.0, 1.0);

    vec2 q = uv * vec2(itemSize.x / itemSize.y, 1.0);
    float sweep = (uv.x * 0.7 + uv.y * 0.7) / 1.4;
    float order = clamp(0.72 * orderNoise(q * 55.0)
                        + 0.28 * sweep
                        + 0.06 * (orderNoise(q * 220.0) - 0.5), 0.0, 1.0);
    fragColor = vec4(page(density, uv, px), drawingOrder(order), 0.0, 1.0);
}
