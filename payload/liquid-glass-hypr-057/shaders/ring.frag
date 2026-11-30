#version 300 es
precision highp float;

// ring.frag — liquid glass for Hyprland window borders.
//
// The refraction is the ORIGINAL glass lens, evaluated over the whole window
// pane exactly like a pill (same f_func curve, same shape math): the band
// shows the rim of the pane's field, where the displacement is strongest.
// Only the displayed area differs (band vs pill), never the field itself.
// The curve reuses the pill keys (one material); D alone is border-owned
// (uLD, border_d) because rims want a steeper profile than pill bodies.

in vec2 v_texcoord; // spans the DRAW quad (== captured region)
layout(location = 0) out vec4 fragColor;

uniform sampler2D uBlur;  // half-res capture of the draw quad region

uniform vec4  uInner;     // inner (window) box x,y,w,h, fb px in quad space
uniform vec2  uQuadSize;  // draw quad size, fb px (== captured region)
uniform float uThick;     // scaled border thickness, fb px
uniform float uRound;     // outer corner radius, fb px
uniform vec3  uTint;      // border gradient color 1 (sRGB 0..1)
uniform vec3  uTint2;     // border gradient color 2 (animated fades)
uniform float uLerp;      // gradient 1->2 mix
uniform float uTintMix;   // tint strength (the shared opacity setting)
uniform float uA;         // fade alpha from the border data
uniform float uThrow;     // max lens throw, fb px (<= capture bleed)
uniform vec2  uWinSize;   // window (inner box) size, fb px
uniform float uWinR;      // window corner radius, fb px (windows path)
uniform vec4  uWinRadii;  // inner lens radii tl,tr,br,bl, fb px (pill path)
uniform vec4  uRadii;     // outer radii tl,tr,br,bl, fb px (pill path)
uniform float uUseRadii;  // 0 = single uRound (windows), 1 = vec4 uRadii (layers)
uniform float uFadeTop;   // fade: alpha mult at one end (axis -dir)
uniform float uFadeMid;   // fade: alpha mult at center
uniform float uFadeBottom;// fade: alpha mult at other end (axis +dir)
uniform float uFadeAngle; // fade axis rotation, degrees (0 = vertical)
uniform vec2  uFlare;     // notch flare shoulders (left, right), fb px, 0 = off
uniform float uPush;      // band outward push: 0.5 windows, 0.0 layer pills
uniform float uSquircleF; // shared corner smoothing 0..1 (0 = circular, must match glass.frag + QML)
uniform vec3  uShadowColor; // drop shadow color (matugen hue, like pills)
uniform float uShadowA;   // drop shadow strength (0 = off, e.g. layer rings)
uniform vec2  uShadowOff; // shadow cast offset, fb px
uniform float uShadowBlur;// shadow softness, fb px
uniform vec2  uShape;     // glassWidth, glassHeight (pill keys)
uniform float uLA;
uniform float uLB;
uniform float uLC;
uniform float uLD;        // border-owned D (border_d, default 30)
uniform float uLFPower;
uniform float uLogCME;    // precomputed log(uLC * M_E), exp fast path
uniform float uGlowW;     // angular glow: pill keys (one material)
uniform float uGlowE0;
uniform float uGlowE1;
uniform float uGlowT;     // bright-cap threshold (0 = old full-lobe look)
uniform float uGlowBias;  // ...except the bias, which is border-owned
// Apple Liquid Glass edge light (window path). A crisp rim line just inside
// the silhouette, lit by two opposite simulated sources (top-left key +
// bottom-right fill), each fading along the edge away from its corner, plus
// an inner rim shade. Colour is lifted from the backdrop (CoreAnimation's
// vibrantColorMatrix), not a fixed white.
uniform float uRimLight;    // 1 = replace the legacy bevel/glow trio
uniform float uRimStrength; // master gain
uniform float uRimWidth;    // rim line width, fb px
uniform float uRimAngle;    // light direction, degrees (0 = right, 90 = up)
uniform float uRimSplay;    // light wrap around the flanks, 0..1
uniform float uRimShade;    // inner rim shadow strength, 0..1
// Window border rings: put the rim line on the band's INNER edge (the window
// content edge) instead of the outer edge, shifted by uRimShift fb px. This
// closes the half-pixel gap between a border rim and the content it outlines.
uniform float uRimAtInner;
uniform float uRimShift;
// Window borders: sample the highlight from the backdrop OUTSIDE the content
// (the border band) instead of from the content pixels under the line.
uniform float uRimSampleShift;
// 1 = draw ONLY the rim highlight (no tint/base band). Rim-only mode uses
// this so the band geometry can sit on the content edge without painting an
// opaque "thick border" over it.
uniform float uRimOverlay;

const float M_E = 2.718281828459045;

float sdRoundBox(vec2 p, vec2 halfSize, float r) {
    vec2 q = abs(p) - halfSize + r;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

float sdRoundBox4(vec2 p, vec2 b, vec4 r) {
    // r = (topLeft, topRight, bottomRight, bottomLeft). Shader space is
    // y-down (top edge has negative p.y), so pick top/bottom rows by sign.
    float rt = (p.x > 0.0) ? r.y : r.x; // top row: TR : TL
    float rb = (p.x > 0.0) ? r.z : r.w; // bottom row: BR : BL
    float rad = (p.y > 0.0) ? rb : rt;
    vec2 q = abs(p) - b + rad;
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - rad;
}

// Squircle rounded box: same quadrant-picked radii as sdRoundBox4, corner
// arc is a superellipse of exponent n. Reduces exactly to sdRoundBox4 at
// n = 2; radius-0 corners take the exact box path.
float sdSquircleBox4(vec2 p, vec2 b, vec4 r, float n) {
    float rt = (p.x > 0.0) ? r.y : r.x;
    float rb = (p.x > 0.0) ? r.z : r.w;
    float rad = (p.y > 0.0) ? rb : rt;
    vec2 ap = abs(p);
    vec2 c = b - vec2(rad);
    if (rad > 0.01 && ap.x > c.x && ap.y > c.y) {
        if (n <= 2.001)
            return length(ap - c) - rad; // exact circle
        // L^n norm field: 0 exactly on the superellipse, exact circle at
        // n = 2, bounded and monotone in the corner interior. The previous
        // first-order form (num/den) is only valid within a few px of the
        // surface: one corner-width inside it dives to -100..-1000px, so
        // dist / lensMask / glow saturate and step hard along x = b.x - rad
        // and y = b.y - rad (a square bite out of every inner corner).
        vec2 q = (ap - c) / rad;
        return (pow(pow(q.x, n) + pow(q.y, n), 1.0 / n) - 1.0) * rad;
    }
    vec2 q2 = ap - b + vec2(rad);
    return min(max(q2.x, q2.y), 0.0) + length(max(q2, 0.0)) - rad;
}

// Box SDF honouring uSquircleF (must match glass.frag's sdPillBox4 exactly,
// or the 1px ring sits off the glass edge leaving a backdrop hairline — most
// visible along the notch fillets). Both paths use it: windows feed the same
// superellipse exponent Hyprland clips their content with
// (decoration:rounding_power), so the ring and the window edge share one
// silhouette. uSquircleF = 0 falls back to the exact circular box.
float sdPillBox4(vec2 p, vec2 b, vec4 r) {
    if (uSquircleF <= 0.0005)
        return sdRoundBox4(p, b, r);
    return sdSquircleBox4(p, b, r, 2.0 + 4.0 * uSquircleF);
}

// Same overlay as glass.frag (0.5 = neutral): the bevel/shade/sheen trio
// below must composite identically to the pills' or the two will never
// read as one material.
vec3 overlay(vec3 base, vec3 blend) {
    vec3 lo = 2.0 * base * blend;
    vec3 hi = 1.0 - 2.0 * (1.0 - base) * (1.0 - blend);
    return mix(lo, hi, step(vec3(0.5), base));
}

float sdBox2(vec2 p, vec2 b) {
    vec2 q = abs(p) - b;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0);
}

// Polynomial smooth-min for NORMALS ONLY (see glass.frag): exact min
// outside the k-band, so the interior medial ridge of a hard union stops
// flipping the glow direction along a visible line.
float sminN(float a, float b, float k) {
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return mix(b, a, h) - k * h * (1.0 - h);
}

// Lens-field SDF at a window-space point, for the per-pixel glow normal.
// Reads the same uniforms as main so the differences stay in window space.
// Both paths honour uSquircleF (must match the glass body lens field).
float sdLensAt(vec2 wpx) {
    vec2 sp = wpx * vec2(3.5) / vec2(max(uShape.x, 0.1), max(uShape.y, 0.1));
    return (uUseRadii > 0.5) ? sdPillBox4(sp, uWinSize * 0.5, uWinRadii)
                             : sdPillBox4(sp, uWinSize * 0.5, vec4(uWinR));
}

// Notch flare fillet in window space (fb px, exact): same concave fillet as
// glass.frag (flare box INTERSECT outside-of-disc about the box outer-bottom
// corner), relative to the inner (window) box. 1e9 = off -> union no-op.
// Always circular, matching glass.frag and QML's BarFlare (smoothing 0): the
// squircle version collapses toward the tab, so the ring would hug a much
// smaller arc than the circular hairline drawn on top. uSquircleF still
// shapes the body corners in sdLensAt/sdPillBox4.
float sdFlareWinJoin(vec2 wpx, vec2 winSize, vec2 fl, float join) {
    vec2 halfW = winSize * 0.5;
    float sdFl = 1e9;
    if (fl.x > 0.01) {
        float f = fl.x;
        vec2 bc = vec2(-halfW.x - f * 0.5 + join * 0.5, -halfW.y + f * 0.5);
        vec2 cc = vec2(-halfW.x - f, -halfW.y + f);
        float disc = f - length(wpx - cc);
        sdFl = min(sdFl, max(sdBox2(wpx - bc, vec2((f + join) * 0.5, f * 0.5)), disc));
    }
    if (fl.y > 0.01) {
        float f = fl.y;
        vec2 bc = vec2(halfW.x + f * 0.5 - join * 0.5, -halfW.y + f * 0.5);
        vec2 cc = vec2(halfW.x + f, -halfW.y + f);
        float disc = f - length(wpx - cc);
        sdFl = min(sdFl, max(sdBox2(wpx - bc, vec2((f + join) * 0.5, f * 0.5)), disc));
    }
    return sdFl;
}

// See glass.frag: the flare box overlaps the body so the shared edge is
// inside the silhouette instead of being an SDF boundary. Otherwise the
// ring, glow and shadow draw a seam along the joint. The lens keeps the
// original box (see the dist call below) so it stays on the real arc.
float flareWinJoin(vec2 winSize) {
    return clamp(min(winSize.x, winSize.y) * 0.6, 8.0, 40.0);
}

float sdFlareWin(vec2 wpx, vec2 winSize, vec2 fl) {
    return sdFlareWinJoin(wpx, winSize, fl, 0.0);
}

float sdFlareWinJoinU(vec2 wpx, vec2 winSize, vec2 fl) {
    return sdFlareWinJoin(wpx, winSize, fl, flareWinJoin(winSize));
}

// Lens-space union of the pill lens and the flare (for glow normals/dist):
// the Win-space flare SDF scaled into lens units (exact for the default
// isotropic 3.5 shape keys, close otherwise). Flare off -> sdLensAt exactly.
float sdLensUnionAt(vec2 wpx) {
    float base = sdLensAt(wpx);
    if (uFlare.x <= 0.01 && uFlare.y <= 0.01)
        return base;
    float lensScale = 3.5 / max((uShape.x + uShape.y) * 0.5, 0.1);
    return min(base, sdFlareWinJoinU(wpx, uWinSize, uFlare) * lensScale);
}

// Rounded lens union for glow normals: same field through sminN so the
// medial ridge between pill and fillet relaxes instead of flipping the
// light direction along the joint. Flare off -> sdLensAt exactly.
float sdLensRoundAt(vec2 wpx, float k) {
    float base = sdLensAt(wpx);
    if (uFlare.x <= 0.01 && uFlare.y <= 0.01)
        return base;
    float lensScale = 3.5 / max((uShape.x + uShape.y) * 0.5, 0.1);
    return sminN(base, sdFlareWinJoinU(wpx, uWinSize, uFlare) * lensScale, k);
}

void main() {
    vec2 p = v_texcoord * uQuadSize;

    vec2 outerSize = uInner.zw + 2.0 * uThick;
    vec2 center = uInner.xy + uInner.zw * 0.5;
    // Both paths honour uSquircleF (must match the glass body exactly).
    float sd = (uUseRadii > 0.5) ? sdPillBox4(p - center, outerSize * 0.5, uRadii)
                                 : sdPillBox4(p - center, outerSize * 0.5, vec4(uRound));

    // Outward push: windows sit the band on their own edge pixels (0.5 splits
    // the difference); layer pills have only backdrop underneath, so any push
    // leaves a visible backdrop hairline between glass and ring (uPush=0).
    float push = uPush;
    // Notch flare shoulders (bar tabs): concave fillets (see glass.frag for
    // the tangency proof), unioned into the ring SDF so the 1px frame
    // follows the whole notch silhouette uniformly — one shape, one frame,
    // no start points, no missing segments. Flares off -> 1e9 -> no-op.
    // Circular (see sdFlareWin): the QML shoulder arc is smoothing 0, so the
    // ring must use the same circle or it hugs a much tighter corner than
    // the hairline drawn over it.
    {
        float sdFlR = 1e9;
        float join = clamp(min(uInner.z, uInner.w) * 0.6, 8.0, 40.0);
        if (uFlare.x > 0.01) {
            float f = uFlare.x;
            vec2 bc = vec2(uInner.x - f * 0.5 + join * 0.5, uInner.y + f * 0.5);
            vec2 cc = vec2(uInner.x - f, uInner.y + f);
            float disc = f - length(p - cc);
            sdFlR = min(sdFlR, max(sdBox2(p - bc, vec2((f + join) * 0.5, f * 0.5)), disc));
        }
        if (uFlare.y > 0.01) {
            float f = uFlare.y;
            vec2 bc = vec2(uInner.x + uInner.z + f * 0.5 - join * 0.5, uInner.y + f * 0.5);
            vec2 cc = vec2(uInner.x + uInner.z + f, uInner.y + f);
            float disc = f - length(p - cc);
            sdFlR = min(sdFlR, max(sdBox2(p - bc, vec2((f + join) * 0.5, f * 0.5)), disc));
        }
        sd = min(sd, sdFlR);
    }
    float aa = fwidth(sd) * 0.5 + 1e-4;
    float inOuter = 1.0 - smoothstep(push - aa, push + aa, sd);
    float inInner = smoothstep(-uThick + push - aa, -uThick + push + aa, sd);
    float band = inOuter * inInner;

    // Interior margin: no band and no shadow can exist here (the shadow is
    // outside the outer silhouette and is masked by the same smoothstep).
    // Skip the fade-axis math and the shadow SDF/exp for pixels the scissor
    // still lets through near the inner corners.
    if (band <= 0.001 && sd < push - aa)
        discard;

    // Fade axis (shared by ring + shadow): rotated top -> mid -> bottom.
    vec2 wuv = (p - uInner.xy) / uWinSize;
    float fang = radians(uFadeAngle);
    vec2 fdir = vec2(sin(fang), cos(fang));
    vec2 fpx = (wuv - vec2(0.5)) * uWinSize;
    float fmax = max(0.5 * (abs(uWinSize.x * fdir.x) + abs(uWinSize.y * fdir.y)), 1e-4);
    float wy = clamp(dot(fpx, fdir) / fmax * 0.5 + 0.5, 0.0, 1.0);
    float vf = (wy < 0.5) ? mix(clamp(uFadeTop, 0.0, 1.0), clamp(uFadeMid, 0.0, 1.0), wy * 2.0)
                          : mix(clamp(uFadeMid, 0.0, 1.0), clamp(uFadeBottom, 0.0, 1.0), (wy - 0.5) * 2.0);

    // Drop shadow (same material as pills): exp falloff outside the outer
    // shape, cast by uShadowOff. Masked to outside-only so it never darkens
    // the window interior. uShadowA = 0 disables (layer rings: the glass
    // pass already shadows the pill).
    // PERF: skip SDF+exp when shadow effectively off (alpha~0), and when the
    // pixel is inside the outer silhouette (the shadow is masked to zero
    // there by the same smoothstep, so the SDF/exp cannot contribute).
    float shA = 0.0;
    if (clamp(uShadowA, 0.0, 1.0) > 0.003 && sd > push - aa) {
    float sdSh = (uUseRadii > 0.5) ? sdPillBox4(p - center - uShadowOff, outerSize * 0.5, uRadii)
                                   : sdPillBox4(p - center - uShadowOff, outerSize * 0.5, vec4(uRound));
    shA = exp(-max(sdSh, 0.0) / max(uShadowBlur, 1.0)) * clamp(uShadowA, 0.0, 1.0);
    shA *= smoothstep(push - aa, push + aa, sd);
    }
    if (band <= 0.001) {
        if (shA <= 0.003)
            discard;
        fragColor = vec4(uShadowColor, shA * vf);
        return;
    }

    // Original lens over the whole pane: window-uv through f_func, displaced
    // like a pill, throw capped to the capture bleed. The draw quad IS the
    // capture region, so quad-px / quad-size == capture uv.
    vec2 winPx = (wuv - vec2(0.5)) * uWinSize;
    vec2 sp = winPx * vec2(3.5) / vec2(max(uShape.x, 0.1), max(uShape.y, 0.1));
    float rMax = max(min(uWinSize.x, uWinSize.y) * 0.5, 1.0);
    float sdLens = (uUseRadii > 0.5) ? sdPillBox4(sp, uWinSize * 0.5, uWinRadii)
                                     : sdPillBox4(sp, uWinSize * 0.5, vec4(uWinR));
    float dist = clamp(-sdLens / rMax, 0.0, 1.0);
    // Per-pixel lens-field normal (finite differences — derivatives facet).
    // The lens field is smooth and outward throughout the band, unlike the
    // band SDF (flips mid-band) or the center offset (singular).
    // Flare-aware when shoulders are live: the pill-only lens reads dist 0
    // and pill-ward normals inside the fillets, stepping the refraction and
    // the glow direction along the tie curve (the visible joint seam).
    // Flare off -> sdLensUnionAt is sdLensAt exactly, pixel-identical.
    // Normals go through the ROUNDED union: the hard union's medial ridge
    // would still flip the light direction along a line into the tab.
    // PERF: normals (4x SDF) only feed the legacy glow and the Apple rim
    // line below — skip both when neither is enabled.
    vec2 glowN = vec2(0.0, -1.0);
    bool doGlow = (abs(uGlowW) > 0.001 || abs(uGlowBias) > 0.001);
    bool needN = doGlow || uRimLight > 0.5;
    if (needN) {
    float lgx = sdLensRoundAt(winPx + vec2(1.0, 0.0), 3.0) - sdLensRoundAt(winPx - vec2(1.0, 0.0), 3.0);
    float lgy = sdLensRoundAt(winPx + vec2(0.0, 1.0), 3.0) - sdLensRoundAt(winPx - vec2(0.0, 1.0), 3.0);
    glowN = vec2(lgx, lgy) / max(length(vec2(lgx, lgy)), 1e-4);
    }
    if (uFlare.x > 0.01 || uFlare.y > 0.01) {
        float sdFlW = sdFlareWin(winPx, uWinSize, uFlare);
        dist = max(dist, clamp(-sdFlW / rMax, 0.0, 1.0));
    }
    float fx = clamp(uLogCME > 0.0001
        ? 1.0 - uLB * exp((-uLD * dist - uLA) * uLogCME)
        : 1.0 - uLB * pow(uLC * M_E, -uLD * dist - uLA), 0.0, 2.0);
    // fPower fast paths (same as glass.frag): 1 = identity, 0.5 = sqrt.
    float refract;
    if (abs(uLFPower - 1.0) < 0.001)
        refract = max(fx, 0.0001);
    else if (abs(uLFPower - 0.5) < 0.001)
        refract = sqrt(max(fx, 0.0001));
    else
        refract = pow(max(fx, 0.0001), uLFPower);
    vec2 rvec = (wuv - vec2(0.5)) * 2.0 * (refract - 1.0) * 0.18;
    vec2 dispPx = rvec * uWinSize;
    float m = length(dispPx);
    if (m > uThrow)
        dispPx *= uThrow / max(m, 1e-4);
    vec2 sampleUV = clamp((p + dispPx) / uQuadSize, vec2(0.001), vec2(0.999));
    vec3 refr = texture(uBlur, sampleUV).rgb;

    // Pill-identical linear tint semantics (the opacity is the mix).
    vec3 tint = mix(uTint, uTint2, clamp(uLerp, 0.0, 1.0));
    vec3 col = mix(refr, tint, clamp(uTintMix, 0.0, 1.0));

    // Glow is computed below, after d, so its mask hugs the frame bevel.

    // The pill overlay trio compressed onto the band: d runs 0 at the outer
    // boundary to 1 at the inner (both shifted by push, so the split travels
    // with the band). Same components, same blend, same order as the pills.
    float d = clamp((push - sd) / max(uThick, 1e-3), 0.0, 1.0);

    // Apple Liquid Glass rim light. This is the "light line" from the iOS 26
    // material, not a gradient border: two opposite simulated sources light
    // the two facing edges, each source fades along the edge away from its
    // corner, and the highlight is tinted by the backdrop rather than a fixed
    // colour. The rim lives at d = 0 (outer silhouette) and falls off inward
    // over uRimWidth.
    if (uRimLight > 0.5) {
        float ang = radians(uRimAngle);
        // Screen y grows down; negate sin so 90° means "light from above".
        vec2 Lxy = normalize(vec2(cos(ang), -sin(ang)));
        vec2 Lxy2 = -Lxy; // second simulated source: opposite corner
        vec2 n = glowN;
        float splay = clamp(uRimSplay, 0.0, 1.0);

        // Apple lights glass from two opposite corners (top-left key +
        // bottom-right fill), not one light with a weak far-side reflection.
        // max() makes the two facing edges bright and leaves the other two
        // flanks at splay, which is what the iOS material shows.
        float lit1 = splay + (1.0 - splay) * max(dot(n, Lxy), 0.0) * max(dot(n, Lxy), 0.0);
        float lit2 = splay + (1.0 - splay) * max(dot(n, Lxy2), 0.0) * max(dot(n, Lxy2), 0.0);
        // The light is local, not a uniform wash along the whole edge: fade
        // each source with position along the edge, brightest at its corner.
        vec2 pn = (wuv - vec2(0.5)) * 2.0;
        float fade1 = smoothstep(-0.10, 1.10, dot(pn, Lxy));
        float fade2 = smoothstep(-0.10, 1.10, dot(pn, Lxy2));
        float dir  = max(lit1 * fade1, lit2 * fade2);

        // Crisp hairline at the silhouette with a softer veil. d is
        // 0 at the outer edge and 1 at the inner edge of the band, so the
        // physical distance inward is d * uThick.
        // Distance from the lit edge for the falloff. For a window rim this
        // must come from the CONTENT SDF: the outer band SDF is a superellipse
        // pseudo-distance, and its inner level set is not the window's corner
        // curve (that only holds for a circle), so deriving the inner edge
        // from it drifts off the real corners.
        float insidePx;
        if (uRimAtInner > 0.5) {
            vec2  ic   = uInner.xy + uInner.zw * 0.5;
            float sdIn = (uUseRadii > 0.5)
                             ? sdPillBox4(p - ic, uInner.zw * 0.5, uWinRadii)
                             : sdPillBox4(p - ic, uInner.zw * 0.5, vec4(uWinR));
            insidePx = max(sdIn, 0.0) - uRimShift;
        } else {
            insidePx = d * uThick;
        }
        insidePx = abs(insidePx);
        float rimW = max(uRimWidth, 0.5);
        float hair = exp(-insidePx / max(rimW * 0.45, 0.5));
        float line = exp(-insidePx / rimW);
        float veil = exp(-insidePx / max(rimW * 2.0, 1.0));

        // Backdrop-derived highlight: saturation pop + luminance lift, the
        // same job as CoreAnimation's vibrantColorMatrix. Window border rims
        // sit on the content edge, where the framebuffer holds the window
        // itself; sample a little outward so the highlight still comes from
        // the backdrop instead of going dark against the content.
        vec3 rimRefr = refr;
        if (uRimSampleShift > 0.01) {
            vec2 rnS = normalize(glowN + vec2(1e-5));
            vec2 ruv = clamp((p + rnS * uRimSampleShift) / uQuadSize, vec2(0.001), vec2(0.999));
            rimRefr = texture(uBlur, ruv).rgb;
        }
        float lum = dot(rimRefr, vec3(0.3, 0.59, 0.11));
        vec3 vivid = clamp(vec3(lum) + (rimRefr - vec3(lum)) * 2.2, 0.0, 1.0);
        // Keep a small white floor: on a dark terminal/wallpaper the backdrop
        // copy alone would leave the rim invisible, which reads as "no rim".
        vec3 hi = mix(vivid * 1.45 + vec3(0.05), vec3(0.96), 0.32);

        float rimShape = hair * 0.62 + line * 0.24 + veil * 0.08;
        float rim = clamp(rimShape * dir * uRimStrength * 1.5, 0.0, 1.0);
        col = mix(col, hi, rim);

        // Inner rim shadow: the lit face gets a hairline of depth, the
        // shaded face a little more, like a real bevel.
        float inner = smoothstep(0.35, 1.0, d);
        float shade = inner * clamp(uRimShade, 0.0, 1.0)
                    * (0.30 + 0.70 * (1.0 - clamp(dir, 0.0, 1.0)));
        col *= 1.0 - shade;

        // Keep a dark seam on the outside so the rim reads against light
        // wallpapers instead of dissolving into them.
        float seam = mix(0.94, 1.0, smoothstep(0.0, 0.45, d));

        // Rim-only overlay: emit just the lit line, no tint/base band. This is
        // what keeps "rim lighting alone" from reading as a thick border.
        if (uRimOverlay > 0.5) {
            fragColor = vec4(hi * (1.0 - shade) * seam, rim * band * uA);
            return;
        }

        // No rotated fade here: Apple's rim is uniform around the pane.
        fragColor = vec4(col * seam, band * uA);
        return;
    }

    // Bipolar diagonal frame glow: strongest at the outer rim, riding with
    // the bevel trio (d = 0 outer -> 1 inner), directional via the
    // lens-field normal. Two identical poles, true-zero nodes.
    // Layer 1 (multiplicative, kept) + layer 2 (plain white additive, 33%).
    // PERF: skip atan+sin entirely when glow off (doGlow from normals above).
    // Keep these outside the branch: the frame-relief block below re-applies
    // them after resampling the displaced backdrop.
    float g = 0.0;
    float edgeMask = 0.0;
    float glow = 1.0 + uGlowBias;
    if (doGlow) {
    float graw = abs(sin(atan(glowN.y, glowN.x) - 0.5 - 0.4363323129));
    // Same bright-cap narrowing as glass.frag (one material): soft
    // threshold, peak-preserving, eased cut.
    float gcap = clamp((graw - uGlowT) / max(1.0 - uGlowT, 1e-3), 0.0, 1.0);
    gcap = gcap * gcap * (3.0 - 2.0 * gcap);
    float kdir = 1.0 - smoothstep(0.0, 1.0, d);
    g = mix(0.0, gcap, kdir);
    edgeMask = (1.0 - smoothstep(0.0, 1.0, d)) * 0.5;
    glow = g * uGlowW * edgeMask + 1.0 + uGlowBias;
    col *= glow;
    col += vec3(1.0) * (g * edgeMask) * 0.33;
    } // end glow early-out
    float bevel = 1.0 - smoothstep(0.15, 0.55, d);
    float shade = smoothstep(0.45, 0.85, d);
    vec2 rad = (wuv - vec2(0.5)) * 2.0;
    vec2 rn = rad / max(length(rad), 1e-4);
    float sheen = clamp(-rn.y * 0.5 + 0.5, 0.0, 1.0);
    sheen *= sheen;
    float hi = bevel * 0.30 + sheen * 0.25;
    // DIAGNOSTIC: same 10% treatment as glass.frag (0.02 vs 0.20).
    float lo = shade * 0.02;
    col = overlay(col, clamp(vec3(0.5) + vec3(hi - lo) * 0.5, 0.0, 1.0));

    // Ring alpha carries the shared rotated fade (vf computed above).
    // 1/1/1 = no fade. Only alpha fades — refraction/tint stay.
    fragColor = vec4(col, band * uA * vf);
}
