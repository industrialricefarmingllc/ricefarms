#version 300 es
precision highp float;

// Liquid glass pill / superellipse.
//
// Ported from the Quickshell liquidglass_true.frag with two structural
// changes:
//   1. The 49-tap brute-force blur is gone. The background arrives
//      pre-blurred (uBlur, half-res pyramid); this pass does one tap.
//   2. No Qt prelude: v_texcoord spans the pill rect 0..1 (set up by the
//      caller via projectBoxToTarget + scissor, same as Hyprland's own
//      textured quads).
//
// Coordinate spaces: everything below is in framebuffer pixels of the
// capture texture, except vUv which is pill-local 0..1. uBox is the pill
// size in the same pixels as uCapture, so the refraction math is
// resolution-independent, exactly like the QML original.

in vec2 v_texcoord; // spans the DRAW quad (pill + shadow margin, see uPad)

uniform vec4 uPad; // pill subrect inside the draw quad (min.xy, size.xy)
layout(location = 0) out vec4 fragColor;

uniform sampler2D uBlur;  // half-res blurred behind-widget region
uniform sampler2D uSharp; // half-res sharp capture, same region/UVs as uBlur
uniform float uRimBlur;   // 0 regular user-blur, 1 over-rim sharp->r3 ramp
uniform vec2 uCapOrigin;  // pill origin inside capture, in capture UV
uniform vec2 uCapScale;   // pill size / capture size (shared by both textures)
uniform vec2 uTexel;      // 1 / uBlur size (dither + CA texel step)
uniform vec3 uBaseColor;
uniform float uPower;   // powerFactor
uniform vec2  uShape;   // glassWidth, glassHeight
uniform float uA;
uniform float uB;
uniform float uC;
uniform float uD;
uniform float uFPower;
uniform float uNoise;
uniform float uCA; // chromatic aberration in the refraction taps (0 = off)
uniform float uDetail; // detail preservation 0..1 (0 = old flat tint mix)
uniform float uLensBand; // 0 full-field lens (pills), 1 band-confined (windows)
uniform float uOverRim; // 0 glass under content, 1 rim-only overdraw (windows)
uniform float uGlowW;
uniform float uGlowB;
uniform float uGlowE0;
uniform float uGlowE1;
uniform float uGlowT; // bright-cap threshold (0 = old full-lobe look)
uniform float uUsePill;
uniform int uMaskOn;      // 1 = clip to a circle (launcher iris reveal)
uniform vec2 uMaskCenter; // circle centre relative to pill centre, fb px
uniform float uMaskRadius; // circle radius, fb px
uniform vec4  uRadii; // tl, tr, br, bl corner radii, framebuffer px
uniform vec2  uFlare; // notch flare shoulders (left, right), fb px, 0 = off
uniform float uSquircleF; // shared corner smoothing 0..1 (0 = circular, 0.5 = squircle n=4)
uniform vec2  uBox;   // pill size, framebuffer px
// Meander relief carved into the window glass surface (LG_WINDOW only).
// Unlike a decorative overlay, this is a heightfield on the glass body: it
// perturbs the lens/refraction, the rim normal and the surface highlight, so
// the pattern changes the material itself.
uniform float uGlassMesh;   // 1 = on
uniform float uMeshBand;    // band width inside the glass edge, px
uniform float uMeshPeriod;  // meander tile period, px
uniform float uMeshWidth;   // stroke half-width, px
uniform float uMeshDepth;   // relief height / normal strength
uniform float uMeshRefract; // refraction gain
uniform float uMeshHoles;   // 1 = cut enclosed meander pockets out of the glass
uniform vec2  uMeshView;    // camera azimuth (screen space, unit)
uniform float uMeshAngle;   // camera elevation above the surface, radians (0 = straight-on)
uniform float uMeshExtrude; // physical relief thickness, px
uniform float uMeshShear;   // parallax = extrude * tan(angle), px
uniform float uMeshPattern; // 0 Greek, 1 egg-and-dart, 2 bead-and-reel, 3 whiskey
uniform float uMeshGap;     // whiskey: inner gap half-width, in cell units
// Live Lucid surface-pattern tile (mesh_pattern=4). Alpha is the heightfield.
uniform sampler2D uPatternTex;
uniform float     uPatternOn;
uniform float     uPatternCell; // tile width along the edge, px
uniform float     uPatternAspect; // tile width / height
uniform float     uPatternThick;  // dilation radius for thin strokes, px
uniform float     uPatternSoft;   // bevel/blur radius rounding the stroke, px
uniform float     uMeshBevel;     // border molding amplitude across the band, 0..2
uniform float     uPatternIntensity; // overall pattern relief/opacity multiplier
// Live SVG pattern applied to the whole glass surface (Lucid solid-surface
// scale), separate from the border relief.
uniform float     uSurfPatternOn;
uniform float     uSurfPatternCell;
uniform float     uSurfPatternAspect;
uniform float     uSurfPatternDepth;   // relief height fraction (0..1)
uniform float     uSurfPatternFrost;   // frosted-glass material on pattern strokes
uniform float     uSurfPatternOpacity; // faint ink/pattern blend on glass
uniform float     uSurfPatternRefract; // backdrop displacement, px
uniform float     uSurfPatternScatter; // frosted-glass scatter radius, px
uniform float uOpacity;
uniform float uFade; // window open/close fade 0..1 (LG_WINDOW only; 1 = fully shown)
uniform float uBevW;  // precomputed bevel band (CPU, saves per-fragment log)
uniform float uEdgePx; // precomputed trio width (CPU, saves per-fragment log)
uniform float uLogCME; // precomputed log(uC*M_E) for f_func exp (CPU)
uniform float uUnionOn; // 1 = two-shape liquid union
uniform vec4  uUnionA;  // x,y,w,h in union-local px
uniform vec4  uUnionAR; // tl,tr,br,bl
uniform vec4  uUnionB;
uniform vec4  uUnionBR;
uniform float uUnionK;  // neck width (px)
uniform vec3  uShadowColor;
uniform float uShadowA;
uniform vec2  uShadowOff; // shadow cast offset, framebuffer px (e.g. 0,10)
uniform float uShadowBlur; // softness, framebuffer px
// Apple Liquid Glass edge light. The same material as the window-border ring,
// applied to the glass body itself: two opposite simulated sources light the
// facing edges, each fades along its edge, and an inner bevel shade completes
// the material. Applies to every glass surface (Lucid pills, kitty/zen).
uniform float uRimLight;    // 1 = Apple rim on the glass body
uniform float uRimStrength; // master gain
uniform float uRimWidth;    // hairline width, fb px
uniform float uRimAngle;    // light direction, degrees (0 = right, 90 = up)
uniform float uRimSplay;    // light wrap around the flanks, 0..1
uniform float uRimShade;    // inner rim shadow strength, 0..1

const float M_E = 2.718281828459045;

#ifndef LG_WINDOW
float sdSuperellipse(vec2 p, float n, float r) {
    vec2 pa = abs(p);
    float num = pow(pa.x, n) + pow(pa.y, n) - pow(r, n);
    float den = n * sqrt(pow(pa.x, 2.0 * n - 2.0) + pow(pa.y, 2.0 * n - 2.0)) + 0.00001;
    return num / den;
}
#endif

float sdRoundBox4(vec2 p, vec2 b, vec4 r) {
    // r = (topLeft, topRight, bottomRight, bottomLeft). Shader space is
    // y-down (top edge has negative p.y), so pick top/bottom rows by sign.
    float rt = (p.x > 0.0) ? r.y : r.x; // top row: TR : TL
    float rb = (p.x > 0.0) ? r.z : r.w; // bottom row: BR : BL
    float rad = (p.y > 0.0) ? rb : rt;
    vec2 q = abs(p) - b + rad;
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - rad;
}

// Squircle rounded box: same quadrant-picked radii as sdRoundBox4, but the
// corner arc is a superellipse of exponent n (2 = circle, 4 = classic
// squircle at smoothing f = 0.5 via n = 2 + 4f). Straight edges and
// radius-0 corners take the exact box path, so this reduces exactly to
// sdRoundBox4 at n = 2 (and sdPillBox4 below bypasses it entirely at f = 0
// for bit-identical output including far-field shadow falloff).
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

// Pill/box SDF honouring the shared smoothing uniform. f = 0 takes the
// legacy circular path untouched.
float sdPillBox4(vec2 p, vec2 b, vec4 r) {
    if (uSquircleF <= 0.0005)
        return sdRoundBox4(p, b, r);
    return sdSquircleBox4(p, b, r, 2.0 + 4.0 * uSquircleF);
}

// Refraction depth for the pill/window body. With the default shape 3.5 the
// scaled point equals pillPx, so reuse the silhouette SDF we already have
// instead of paying for a second superellipse evaluation.
float sdDistPill(vec2 pillPx, vec2 halfPx, vec4 radii, float sdPx) {
    float rMax = max(min(uBox.x, uBox.y) * 0.5, 1.0);
    if (abs(uShape.x - 3.5) < 0.001 && abs(uShape.y - 3.5) < 0.001)
        return clamp(-sdPx / rMax, 0.0, 1.0);
    vec2 p = pillPx * 3.5 / vec2(max(uShape.x, 0.1), max(uShape.y, 0.1));
    return clamp(-sdPillBox4(p, halfPx, radii) / rMax, 0.0, 1.0);
}

#ifndef LG_WINDOW
float sdBox2(vec2 p, vec2 b) {
    vec2 q = abs(p) - b;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0);
}

// Polynomial smooth-min (iquilez): exact min outside the k-band, rounded
// inside. For NORMALS ONLY: rounding the SDF ridge removes the medial-line
// direction flip; values stay on the exact union (see main), so refraction
// never swings.
float sminN(float a, float b, float k) {
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return mix(b, a, h) - k * h * (1.0 - h);
}

// Two-shape liquid union. The outer uBox is the union bbox; a/b are
// sub-rects relative to its top-left, so the same shader still has one
// capture, one quad, one shadow and one refraction field.
float sdUnionPill(vec2 p, vec4 a, vec4 ar, vec4 b, vec4 br, float k) {
    vec2 ac = a.xy + a.zw * 0.5 - uBox * 0.5;
    vec2 bc = b.xy + b.zw * 0.5 - uBox * 0.5;
    float da = sdPillBox4(p - ac, a.zw * 0.5, ar);
    float db = sdPillBox4(p - bc, b.zw * 0.5, br);
    if (k <= 0.001)
        return min(da, db);
    return sminN(da, db, k);
}

// Notch flare SDF at an arbitrary pill-space point (same fillet as main:
// flare box INTERSECT outside-of-disc centered on the box outer-bottom
// corner). 1e9 sentinel = flare off -> union no-op.
//
// `join` pushes the box back into the pill (the disc centre and arc stay
// put, so the silhouette is identical). With join=0 the box stops exactly
// on the pill side and min() sees that shared edge as a boundary *inside*
// the finished silhouette: the rim light, the bevel trio and the drop
// shadow all key off the SDF, so they draw a bright/dark line along the
// joint — the notch and its inverted corner read as two surfaces, not one.
// The silhouette/rim/shadow use a join wider than the bevel band; the lens
// depth keeps join=0 because a box edge sunk into the body would otherwise
// raise the refraction far from the arc.
float sdFlareJoin(vec2 q, vec2 halfPx, vec2 fl, float join) {
    float sdFl = 1e9;
    if (fl.x > 0.01) {
        float f = fl.x;
        vec2 bc = vec2(-halfPx.x - f * 0.5 + join * 0.5, -halfPx.y + f * 0.5);
        vec2 cc = vec2(-halfPx.x - f, -halfPx.y + f);
        sdFl = min(sdFl, max(sdBox2(q - bc, vec2((f + join) * 0.5, f * 0.5)), f - length(q - cc)));
    }
    if (fl.y > 0.01) {
        float f = fl.y;
        vec2 bc = vec2(halfPx.x + f * 0.5 - join * 0.5, -halfPx.y + f * 0.5);
        vec2 cc = vec2(halfPx.x + f, -halfPx.y + f);
        sdFl = min(sdFl, max(sdBox2(q - bc, vec2((f + join) * 0.5, f * 0.5)), f - length(q - cc)));
    }
    return sdFl;
}

float flareJoin(vec2 halfPx) {
    return clamp(min(halfPx.x, halfPx.y) * 0.6, 8.0, 40.0);
}

float sdFlareOnly(vec2 q, vec2 halfPx, vec2 fl) {
    return sdFlareJoin(q, halfPx, fl, 0.0);
}

// Notch flares are ALWAYS circular, regardless of uSquircleF. The QML
// shoulder (BarFlare) is drawn with smoothing 0 on purpose: the same
// superellipse turned inside out collapses toward the tab side (at f = 0.8
// the arc is within a pixel of it for most of its height), so a squirclish
// glass fillet reads as a much smaller corner than the circular hairline
// laid over it. uSquircleF still shapes the pill's own corners.
float sdFlareU(vec2 q, vec2 halfPx, vec2 fl) {
    return sdFlareJoin(q, halfPx, fl, flareJoin(halfPx));
}
#endif // LG_WINDOW

float f_func(float x) {
    // Fast path: pow(c*M_E, y) = exp(y*log(c*M_E)); log part is uniform.
    // uLogCME<=0 means old CPU (unset uniform): fall back to pow.
    if (uLogCME > 0.0001)
        return 1.0 - uB * exp((-uD * x - uA) * uLogCME);
    return 1.0 - uB * pow(uC * M_E, -uD * x - uA);
}

float rand(vec2 co) {
    return fract(sin(dot(co, vec2(12.9898, 78.233))) * 43758.5453);
}

float hash(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

// Sine-free hash for the window interior fast path. The expensive part of a
// full-screen pane is per-pixel ALU, and three transcendental sin() taps for
// grain are pure overhead there; this white-noise substitute reads the same.
float hash12(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

// Photoshop-style overlay: 0.5 blend = identity, <0.5 deepens, >0.5 lifts,
// both with the contrast curve intact (unlike add/subtract, which flatten
// toward white/black). Hard step: the two branches meet continuously at
// base 0.5 (both yield the blend value), so no contour appears.
vec3 overlay(vec3 base, vec3 blend) {
    vec3 lo = 2.0 * base * blend;
    vec3 hi = 1.0 - 2.0 * (1.0 - base) * (1.0 - blend);
    return mix(lo, hi, step(vec3(0.5), base));
}


#if defined(LG_WINDOW) || defined(LG_LAYER_MESH)
// Distance to a line segment, px.
float meshSeg(vec2 p, vec2 a, vec2 b) {
    vec2 pa = p - a;
    vec2 ba = b - a;
    float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-6), 0.0, 1.0);
    return length(pa - ba * h);
}

float meshBox(vec2 p, vec2 b) {
    vec2 q = abs(p) - b;
    return length(max(q, vec2(0.0))) + min(max(q.x, q.y), 0.0);
}

// Classical egg-and-dart geometry in tile-local px. Shared by the height and
// the cut-out mask so the raised egg and the hole can never disagree.
void eggDartSDF(vec2 xy, float P, float band, float hw,
                out float eggD, out float neckD, out float dartD, out float railD,
                out float railY0, out float railY1, out float railH) {
    railY0 = band * 0.12;
    railY1 = band * 0.88;
    railH  = max(hw * 0.70, 0.9);
    railD  = min(abs(xy.y - railY0), abs(xy.y - railY1));

    vec2  ec = vec2(P * 0.5, band * 0.50);
    float rx = P * 0.255;
    float ry = band * 0.30;
    // Egg is fatter at the inner edge, tapered toward the outer rail.
    float taper = mix(1.0, 0.80, clamp((ec.y - xy.y) / max(ry, 0.1), 0.0, 1.0));
    vec2  eq = vec2((xy.x - ec.x) / max(rx * taper, 0.1), (xy.y - ec.y) / max(ry, 0.1));
    eggD = (length(eq) - 1.0) * min(rx, ry);

    // Short neck joining the egg to the outer rail.
    float nTop = railY0 + railH * 0.6;
    float nBot = ec.y - ry * 0.86;
    vec2  nq = abs(vec2(xy.x - ec.x, xy.y - (nTop + nBot) * 0.5)) -
               vec2(max(hw * 0.75, 0.8), max((nBot - nTop) * 0.5, 0.5));
    neckD = length(max(nq, vec2(0.0))) + min(max(nq.x, nq.y), 0.0);

    // Dart/leaf at the tile seam, pointed at both rails.
    float dx = min(xy.x, P - xy.x);
    float dy = clamp((xy.y - railY0) / max(railY1 - railY0, 1.0), 0.0, 1.0);
    float dw = P * 0.060 * sin(dy * 3.14159265);
    dartD = dx - max(dw, hw * 0.35);
}

// Bead-and-reel astragal: a domed bead, a turned reel, and a continuous
// round rail. The openwork mask is derived from this same height, so the
// cut-outs are exactly the negative space around the moulding.
float beadReelH(float x, float y, float P, float band, float hw) {
    float railY = band * 0.50;
    float railHalf = max(hw * 0.70, 0.8);
    float railN = clamp(abs(y - railY) / railHalf, 0.0, 1.0);
    float hRail = 1.0 - railN * railN;

    vec2 bc = vec2(P * 0.28, railY);
    float bnx = (x - bc.x) / max(P * 0.20, 0.1);
    float bny = (y - bc.y) / max(band * 0.32, 0.1);
    float hBead = max(0.0, 1.0 - bnx * bnx - bny * bny);

    vec2 rc = vec2(P * 0.72, railY);
    float lenN = abs(x - rc.x) / max(P * 0.11, 0.1);
    float crossN = abs(y - rc.y) / max(band * 0.26, 0.1);
    float hReel = max(0.0, 1.0 - crossN * crossN) * (1.0 - smoothstep(0.72, 1.0, lenN));
    // Raised fillets at the reel ends.
    float rimN = abs(abs(x - rc.x) - P * 0.085) / max(P * 0.020, 0.1);
    float hRim = max(0.0, 1.0 - rimN * rimN) *
                 max(0.0, 1.0 - pow(abs(y - rc.y) / max(band * 0.28, 0.1), 2.0));
    hReel = max(hReel, 0.55 * hRim);

    return max(hRail, max(hBead, hReel));
}

// One repeating Greek-key cell. s is the along-edge coordinate in px, t is
// 0 at the glass edge and 1 at the inner edge of the relief band. Returns a
// smooth raised plateau: 1 on the key line, 0 between.
float meshH(float s, float t, float P, float band, float hw) {
    float x = mod(s, P);
    float y = clamp(t, 0.0, 1.0) * band;
    if (uMeshPattern > 3.5) {
        if (uPatternOn < 0.5)
            return 0.0;
        // The shell's active SVG pattern is rasterized to a seamless tile;
        // use its coverage as the relief height. Sample a native-scale slice
        // of that tile across the band instead of compressing the whole 562px
        // tile into 18px: the latter minifies vertically ~30x and the mipmap
        // averages the pattern into a flat wash.
        float cell  = max(uPatternCell, 1.0);
        float aspect = max(uPatternAspect, 0.05);
        float tileH = cell / aspect;
        float slice = clamp(band / max(tileH, 1.0), 0.0, 1.0);
        float v = 0.5 + (clamp(t, 0.0, 1.0) - 0.5) * slice;
        vec2 puv = vec2(s / cell, v);
        float cov = texture(uPatternTex, puv).a;
        // A restrained dilation restores hairlines eaten by minification
        // without merging neighbouring strokes into one blob.
        if (uPatternThick > 0.001) {
            vec2 r = vec2(uPatternThick / cell, uPatternThick / max(tileH, 1.0));
            cov = max(cov, texture(uPatternTex, puv + vec2( r.x, 0.0)).a);
            cov = max(cov, texture(uPatternTex, puv + vec2(-r.x, 0.0)).a);
            cov = max(cov, texture(uPatternTex, puv + vec2(0.0,  r.y)).a);
            cov = max(cov, texture(uPatternTex, puv + vec2(0.0, -r.y)).a);
        }
        // The raster tile is binary coverage: thresholding it directly leaves
        // flat tops and sub-pixel cliffs, which read as a brittle decal. A
        // small box blur rounds the cross-section into a soft bevel; the
        // height ramp then varies across the shoulder like a polished moulding
        // instead of snapping at the mask edge.
        float soft = cov;
        if (uPatternSoft > 0.001) {
            vec2 rb = vec2(uPatternSoft / cell, uPatternSoft / max(tileH, 1.0));
            soft = 0.2 * (cov
                        + texture(uPatternTex, puv + vec2( rb.x,   0.0)).a
                        + texture(uPatternTex, puv + vec2(-rb.x,   0.0)).a
                        + texture(uPatternTex, puv + vec2( 0.0,  rb.y)).a
                        + texture(uPatternTex, puv + vec2( 0.0, -rb.y)).a);
        }
        // Anti-alias the threshold: the ramp must be at least the per-pixel
        // change in coverage, otherwise minified thin strokes stair-step and
        // shimmer. The floor keeps the bevel shape in slow areas.
        float aa = max(fwidth(soft), 1e-4);
        float w  = clamp(max(0.28, aa * 1.25), 0.28, 0.5);
        return smoothstep(0.5 - w, 0.5 + w, clamp(soft, 0.0, 1.0));
    }
#ifndef LG_NO_WHISKEY
    if (uMeshPattern > 2.5) {
        // Whiskey-tumbler hobnail/cut field, built from a smooth product of
        // cosines. No fract/abs/tent anywhere: the height, normal and
        // curvature are continuous across every cell boundary, so it behaves
        // like polished glass with blended bends instead of a faceted stamp.
        float tt = clamp(t, 0.0, 1.0);
        float base = max(P * 0.300, 4.0);
        float k = 1.20;
        float scale = 1.0 + k * tt;
        float u = s / max(base * scale, 0.1);
        float v = band * log(1.0 + k * tt) / max(k * base, 0.1);
        float field = 0.5 + 0.5 * cos(6.2831853 * u) * cos(6.2831853 * v);
        // The gap is a broad, flat glass valley. Raising the threshold
        // widens it; it grows from a fine seam at the rim to a much larger
        // flat channel toward the pane centre.
        float gap = mix(0.12, clamp(uMeshGap, 0.0, 0.48), tt);
        float top = max(1.0 - gap * 0.35, gap + 0.01);
        return smoothstep(gap, top, field);
    }
#endif
    if (uMeshPattern > 1.5)
        return beadReelH(x, y, P, band, hw);
    if (uMeshPattern > 0.5) {
        float eggD, neckD, dartD, railD, railY0, railY1, railH;
        eggDartSDF(vec2(x, y), P, band, hw, eggD, neckD, dartD, railD, railY0, railY1, railH);
        // Curved moulding profiles, not flat extrusions. The rail is a
        // parabolic astragal, the egg a domed ovolo, the neck a rounded stem,
        // and the dart a tapered leaf with a central ridge.
        float railN = clamp(railD / max(railH, 0.1), 0.0, 1.0);
        float hRail = 1.0 - railN * railN;

        float eggMax = min(P * 0.255, band * 0.30);
        float eggN   = clamp(1.0 + eggD / max(eggMax, 0.1), 0.0, 1.0);
        float hEgg   = 1.0 - eggN * eggN;

        float neckMax = max(hw * 0.75, 0.8);
        float neckN   = clamp(1.0 + neckD / max(neckMax, 0.1), 0.0, 1.0);
        float hNeck   = 1.0 - neckN * neckN;

        float dy     = clamp((y - railY0) / max(railY1 - railY0, 1.0), 0.0, 1.0);
        float dsin   = sin(dy * 3.14159265);
        float dartMax = max(P * 0.060 * dsin, hw * 0.35);
        float dartN  = clamp(1.0 + dartD / max(dartMax, 0.1), 0.0, 1.0);
        float hDart  = (1.0 - dartN * dartN) * (0.35 + 0.65 * dsin);

        return max(hRail, max(hEgg, max(hNeck, hDart)));
    }
    const float y0f = 0.16, y1f = 0.84, y2f = 0.60, y3f = 0.34;
    const float x0f = 0.10, x1f = 0.90, ix0f = 0.46, ix1f = 0.70, ix2f = 0.54;
    float y0 = band * y0f, y1 = band * y1f, y2 = band * y2f, y3 = band * y3f;
    float x0 = P * x0f, x1 = P * x1f;
    float ix0 = P * ix0f, ix1 = P * ix1f, ix2 = P * ix2f;

    float d = meshSeg(vec2(x, y), vec2(0.0, y0), vec2(P, y0));
    d = min(d, meshSeg(vec2(x, y), vec2(x0, y0), vec2(x0, y1)));
    d = min(d, meshSeg(vec2(x, y), vec2(x0, y1), vec2(x1, y1)));
    d = min(d, meshSeg(vec2(x, y), vec2(x1, y1), vec2(x1, y0)));
    d = min(d, meshSeg(vec2(x, y), vec2(ix0, y0), vec2(ix0, y2)));
    d = min(d, meshSeg(vec2(x, y), vec2(ix0, y2), vec2(ix1, y2)));
    d = min(d, meshSeg(vec2(x, y), vec2(ix1, y2), vec2(ix1, y3)));
    d = min(d, meshSeg(vec2(x, y), vec2(ix1, y3), vec2(ix2, y3)));

    // Beveled crest: a short plateau with a ~1px antialiased flank.
    return 1.0 - smoothstep(hw - 0.75, hw + 0.75, d);
}

// Rounded border molding across the relief band, independent of the pattern.
// A bevel with a flat surface: narrow chamfers at the outer silhouette and
// at the blend into the pane, with a wide flat plateau between them. The
// pattern is engraved into that plateau, so the border reads as a machined
// flat bevel rather than a rounded roll.
float meshBevelH(float tt) {
    float x = clamp(tt, 0.0, 1.0);
    return smoothstep(0.0, 0.12, x) * (1.0 - smoothstep(0.80, 1.0, x));
}

// Negative space enclosed by one meander cell. The outer U is the enclosure;
// the inner hook is left as a glass ribbon inside the hole. Returns 1 in the
// hole, 0 on glass.
float meshHole(float s, float t, float P, float band, float hw) {
    float x = mod(s, P);
    float y = clamp(t, 0.0, 1.0) * band;
    if (uMeshPattern > 3.5)
        return 0.0;
#ifndef LG_NO_WHISKEY
    if (uMeshPattern > 2.5)
        return 0.0;
#endif
    if (uMeshPattern > 1.5) {
        float glass = beadReelH(x, y, P, band, hw);
        float inBand = smoothstep(0.05 * band, 0.14 * band, y) *
                       (1.0 - smoothstep(0.86 * band, 0.95 * band, y));
        return inBand * (1.0 - smoothstep(0.0, 0.30, glass));
    }
    if (uMeshPattern > 0.5) {
        float eggD, neckD, dartD, railD, railY0, railY1, railH;
        eggDartSDF(vec2(x, y), P, band, hw, eggD, neckD, dartD, railD, railY0, railY1, railH);
        float eggMask  = 1.0 - smoothstep(-hw * 1.65, hw * 1.65, eggD);
        float neckMask = 1.0 - smoothstep(hw * 0.75 - 1.0, hw * 0.75 + 1.0, neckD);
        float dartMask = 1.0 - smoothstep(hw * 0.90 - 1.0, hw * 0.90 + 1.0, dartD);
        float railMask = 1.0 - smoothstep(railH - 1.0, railH + 1.0, railD);
        float inBand = smoothstep(railY0 + railH, railY0 + railH + 0.75, y) *
                       (1.0 - smoothstep(railY1 - railH - 0.75, railY1 - railH, y));
        float glass = max(railMask, max(eggMask, max(neckMask, dartMask)));
        return inBand * (1.0 - glass);
    }
    float y0 = band * 0.16, y1 = band * 0.84, y2 = band * 0.60, y3 = band * 0.34;
    float x0 = P * 0.10, x1 = P * 0.90;
    float ix0 = P * 0.46, ix1 = P * 0.70, ix2 = P * 0.54;
    float m  = max(hw * 1.25, 1.0);
    float cx = (x0 + x1) * 0.5, cy = (y0 + y1) * 0.5;
    float hx = max((x1 - x0) * 0.5 - m, 0.5);
    float hy = max((y1 - y0) * 0.5 - m, 0.5);
    float rect = max(abs(x - cx) - hx, abs(y - cy) - hy);
    float hook = min(meshSeg(vec2(x, y), vec2(ix0, y0), vec2(ix0, y2)),
                 min(meshSeg(vec2(x, y), vec2(ix0, y2), vec2(ix1, y2)),
                 min(meshSeg(vec2(x, y), vec2(ix1, y2), vec2(ix1, y3)),
                     meshSeg(vec2(x, y), vec2(ix1, y3), vec2(ix2, y3)))));
    float aa = 0.75;
    float inRect = 1.0 - smoothstep(-aa, aa, rect);
    float outHook = smoothstep(hw * 1.20, hw * 1.20 + aa, hook);
    return inRect * outHook;
}
#endif

// The same SVG pattern used by Lucid's solid widget surfaces, applied as a
// relief mesh across the whole glass area at native scale. Coverage (alpha)
// is the heightfield; finite differences give a normal, scaled by
// uSurfPatternDepth (relief height). No colour overlay: the pattern reads as
// a shallow embossed texture in the glass.
// Frosted heightfield: the tile coverage convolved with a scattering kernel.
// This changes the SHAPE of the mesh (soft, diffuse relief) rather than
// painting frost inside it.
float surfFrostH(vec2 q, vec2 fUV) {
    float h = textureLod(uPatternTex, q, 0.0).a * 0.36;
    h += 0.16 * (textureLod(uPatternTex, q + vec2(fUV.x, 0.0), 0.0).a
               + textureLod(uPatternTex, q - vec2(fUV.x, 0.0), 0.0).a
               + textureLod(uPatternTex, q + vec2(0.0, fUV.y), 0.0).a
               + textureLod(uPatternTex, q - vec2(0.0, fUV.y), 0.0).a);
    return h;
}

vec3 surfaceMesh(vec3 col, vec2 uv) {
    if (uSurfPatternOn < 0.5 ||
        (uSurfPatternDepth < 0.001 && uSurfPatternFrost < 0.001 && uSurfPatternOpacity < 0.001 &&
         uSurfPatternRefract < 0.001))
        return col;

    vec2  sp   = uv * uBox;
    float cell = max(uSurfPatternCell, 1.0);
    float ch   = cell / max(uSurfPatternAspect, 0.05);
    vec2  p    = vec2(sp.x / cell, sp.y / ch);
    vec2  d    = vec2(1.0 / cell, 1.0 / ch);
    // Frost radius: convolution of the heightfield AND the backdrop scatter.
    float fr   = uSurfPatternScatter * clamp(uSurfPatternFrost, 0.0, 1.0);
    vec2  fUV  = vec2(fr / cell, fr / ch);

    // The frosted heightfield IS the mesh shape.
    float hC = surfFrostH(p, fUV);
    float hXp = surfFrostH(p + vec2(d.x, 0.0), fUV);
    float hXm = surfFrostH(p - vec2(d.x, 0.0), fUV);
    float hYp = surfFrostH(p + vec2(0.0, d.y), fUV);
    float hYm = surfFrostH(p - vec2(0.0, d.y), fUV);
    vec2  g    = vec2(hXp - hXm, hYp - hYm) * 0.5;
    float shape = smoothstep(0.05, 0.60, hC);

    // Normal from the frosted shape (not the raw tile).
    vec3  l3 = normalize(vec3(-0.55, -0.55, 0.63));
    vec3  n3 = normalize(vec3(-g * (8.0 * uSurfPatternDepth), 1.0));
    float ndl = max(dot(n3, l3), 0.0) / max(l3.z, 1e-4);
    vec3  h3  = normalize(l3 + vec3(0.0, 0.0, 1.0));
    float ndh = max(dot(n3, h3), 0.0);
    float shade = clamp(ndl - 1.0, -0.6, 0.6);
    // Matte frost response: broad, low-amplitude sheen.
    float spec = (pow(ndh, 8.0) - pow(h3.z, 8.0)) * 0.10;
    col *= 1.0 + shade * shape;
    col += vec3(spec) * shape;

    // Scattered refraction THROUGH the frosted shape: displace by the frosted
    // normal, then average several sharp-capture taps so the backdrop is
    // genuinely diffused by the mesh's geometry.
    if (shape > 0.01 && uSurfPatternRefract > 0.001) {
        vec2 baseUV = clamp(uCapOrigin + uv * uCapScale, vec2(0.002), vec2(0.998));
        vec2 refrPx = -g * uSurfPatternRefract;
        vec2 ruv = clamp(baseUV + refrPx * uCapScale / max(uBox, vec2(1.0)), vec2(0.002), vec2(0.998));
        vec2 sUV = fr * uCapScale / max(uBox, vec2(1.0));
        vec3 c0 = texture(uSharp, baseUV).rgb;
        vec3 c1 = texture(uSharp, ruv).rgb * 0.36
                + 0.16 * (texture(uSharp, clamp(ruv + vec2(sUV.x, 0.0), vec2(0.002), vec2(0.998))).rgb
                        + texture(uSharp, clamp(ruv - vec2(sUV.x, 0.0), vec2(0.002), vec2(0.998))).rgb
                        + texture(uSharp, clamp(ruv + vec2(0.0, sUV.y), vec2(0.002), vec2(0.998))).rgb
                        + texture(uSharp, clamp(ruv - vec2(0.0, sUV.y), vec2(0.002), vec2(0.998))).rgb);
        col += (c1 - c0) * shape;
    }

    // Faint pattern ink on the frosted shape (colour only).
    vec4 t = textureLod(uPatternTex, p, 0.0);
    col = mix(col, t.rgb, shape * uSurfPatternOpacity);
    return col;
}

void main() {
    // uv spans the PILL (the draw quad is larger by the shadow margin;
    // uPad maps quad-uv back to pill-uv for all shape math).
    vec2 uv = (v_texcoord - uPad.xy) / uPad.zw;
    // Unscaled SDFs drive edge AA + shadow (pixel units); the scaled copies
    // below drive the refraction look (QML parity).
    vec2 pillPx = (uv - vec2(0.5)) * uBox;
    vec2 halfPx = uBox * 0.5;
    float sdPx;
    float dist;
    // Per-pixel edge normal for the glow (finite differences, set per branch
    // below). Falls back to top-light if the field degenerates.
    vec2 glowN = vec2(0.0, -1.0);
    // True-edge mask driver (0..1 across the bevel band below), set per branch.
    float glowIn = 0.0;
    // Bevel band width: the glow lives within this many px of the true edge
    // (log-curved like the bevel trio, halved). Shared by both shape modes.
    // PERF: precomputed on CPU (uBevW) to save a per-fragment log();
    // fallback computes it here for old CPUs that leave the uniform at 0.
    float bevW = (uBevW > 0.001) ? uBevW
        : max((7.0 + 3.5 * log(1.0 + min(uBox.x, uBox.y) / 30.0)) * 1.5, 4.0);
    float edgePx = (uEdgePx > 0.001) ? uEdgePx
        : (7.0 + 3.5 * log(1.0 + min(uBox.x, uBox.y) / 30.0)) * 9.0;
    // Rim/glow normals are only visible within a few rim widths of the edge:
    // the rim is exp-decayed (largest remaining term ~exp(-8) at 8x width)
    // and the glow's edgeMask is zero past the bevel band. Four extra SDF
    // taps per slow fragment over the rest of the (wide) bevel band are
    // pure waste, so gate them to the band where they can contribute.
    // Relief only exists when a pattern is actually present. With no tile
    // (pattern 4) the glass lens, normals and Apple rim must stay untouched.
    bool meshReliefOn = uGlassMesh > 0.5 && (uMeshPattern < 3.5 || uPatternOn > 0.5);
    float nReach = max(bevW, max(uRimWidth, 0.75) * 8.0);
#if defined(LG_WINDOW) || defined(LG_LAYER_MESH)
    // The relief band can be wider than the rim's normal reach; extend the
    // normal taps so the meander has a valid edge normal all the way in.
    if (meshReliefOn)
        nReach = max(nReach, uMeshBand * 2.0 + 2.0);
#endif
#ifdef LG_WINDOW
    // Window specialization: circular rounded box, no squircle/flare/over-rim.
    // The interior fast path is the important part: a large window is mostly
    // flat pane, so one SDF + one texture tap replaces the full refraction,
    // CA, glow and shadow shader there. Only the bevel/shadow margin reaches
    // the expensive path below.
    sdPx = sdPillBox4(pillPx, halfPx, uRadii);
    // The fast path must be pixel-identical to the slow path at its boundary.
    // At sdPx < -edgePx every term that the slow path adds to the interior is
    // provably zero:
    //   - lensMask = 0 (edgePx > bevW), so refractVec == 0 and CA's doCA gate
    //     (|caVec|^2 > 2.5e-7) is false; the detail term compares the same
    //     taps and is 0 too, regardless of uCA/uDetail;
    //   - the angular glow is edge-masked: glowIn saturates and both kdir and
    //     edgeMask are zero, leaving only the 1+uGlowB multiplier;
    //   - rim/shadow/bevel are edge-local or gated by pillA.
    // So no CA condition belongs here: with ca=0.5 (the current preset) the
    // old `uCA < 0.001` test sent the whole pane down the slow path for an
    // effect that is exactly zero in the interior.
    if (uOverRim < 0.5 && sdPx < -edgePx) {
        vec2 ditherFast = vec2(hash(gl_FragCoord.xy * 0.009) - 0.5,
                               hash(gl_FragCoord.xy * 0.011 + vec2(7.0, 13.0)) - 0.5)
                        * 0.6 * uTexel;
        vec4 bg = texture(uBlur, clamp(uCapOrigin + uv * uCapScale + ditherFast, vec2(0.001), vec2(0.999)));
        if (bg.a < 0.01) {
            bg = vec4(uBaseColor, 1.0);
        } else {
            // Opacity is the tint coverage itself, so the control is linear:
            // half travel is half the tint, not a hidden knee at 0.82.
            float tint = clamp(uOpacity, 0.0, 1.0);
            bg.rgb = mix(bg.rgb, uBaseColor, tint);
            bg.a = 1.0;
        }
        if (uNoise > 0.0005) {
            vec3 n = vec3(hash12(gl_FragCoord.xy * 0.009) - 0.5,
                          hash12(gl_FragCoord.xy * 0.013 + vec2(17.0, 31.0)) - 0.5,
                          hash12(gl_FragCoord.xy * 0.011 + vec2(43.0, 7.0)) - 0.5);
            bg.rgb += n * uNoise * 3.5;
        }
        // Same sub-texel dither as the full path, so the two branches agree
        // at the boundary instead of showing a faint rectangular seam.
        float nDitherFast = (hash(gl_FragCoord.xy * 0.007) - 0.5) * 0.015;
        bg.rgb += vec3(nDitherFast);
        if (abs(uGlowB) > 0.001)
            bg.rgb *= 1.0 + uGlowB;
        // Same top-down sheen as the full path. The full path's top term is
        // NOT multiplied by refract here: near the fast boundary lensMask is
        // zero and refract is depth-dependent, which used to leave a hard
        // rectangle exactly at edgePx.
        float top = 1.0 - smoothstep(0.0, 0.60, uv.y);
        bg.rgb = overlay(bg.rgb, clamp(vec3(0.5) + vec3(top * 0.20) * 0.5, 0.0, 1.0));
        bg.rgb = clamp(bg.rgb, 0.0, 1.0);
        // Open/close fade: scale the pane's alpha instead of skipping the
        // whole glass pass, so a new window's backdrop grows/fades in with
        // its content instead of popping in once the fade finishes.
        bg.rgb = surfaceMesh(bg.rgb, uv);
        fragColor = vec4(bg.rgb, clamp(uFade, 0.0, 1.0));
        return;
    }
    dist = sdDistPill(pillPx, halfPx, uRadii, sdPx);
    glowIn = clamp(-sdPx / bevW, 0.0, 1.0);
    // Edge normal for the Apple rim and the legacy glow. Only the bevel band
    // reaches this point (the interior fast path returned above), so the four
    // extra SDF taps stay confined to the edge. Skip them entirely when both
    // consumers are off (rim_light=0 and glow_weight/bias=0).
    if (-sdPx < nReach && (uRimLight > 0.5 || abs(uGlowW) > 0.001 || abs(uGlowB) > 0.001 || meshReliefOn)) {
        vec4 pr = max(uRadii, vec4(bevW));
        float tgx = sdPillBox4(pillPx + vec2(1.0, 0.0), halfPx, pr) - sdPillBox4(pillPx - vec2(1.0, 0.0), halfPx, pr);
        float tgy = sdPillBox4(pillPx + vec2(0.0, 1.0), halfPx, pr) - sdPillBox4(pillPx - vec2(0.0, 1.0), halfPx, pr);
        glowN = vec2(tgx, tgy) / max(length(vec2(tgx, tgy)), 1e-4);
    }
#else
    if (uUnionOn > 0.5) {
        sdPx = sdUnionPill(pillPx, uUnionA, uUnionAR, uUnionB, uUnionBR, uUnionK);
        float rMax = max(min(uBox.x, uBox.y) * 0.5, 1.0);
        dist = clamp(-sdPx / rMax, 0.0, 1.0);
        vec4 prA = max(uUnionAR, vec4(bevW));
        vec4 prB = max(uUnionBR, vec4(bevW));
        if (-sdPx < nReach && (uRimLight > 0.5 || abs(uGlowW) > 0.001 || abs(uGlowB) > 0.001 || meshReliefOn)) {
            float tgx = sdUnionPill(pillPx + vec2(1.0, 0.0), uUnionA, prA, uUnionB, prB, uUnionK)
                      - sdUnionPill(pillPx - vec2(1.0, 0.0), uUnionA, prA, uUnionB, prB, uUnionK);
            float tgy = sdUnionPill(pillPx + vec2(0.0, 1.0), uUnionA, prA, uUnionB, prB, uUnionK)
                      - sdUnionPill(pillPx - vec2(0.0, 1.0), uUnionA, prA, uUnionB, prB, uUnionK);
            glowN = vec2(tgx, tgy) / max(length(vec2(tgx, tgy)), 1e-4);
        }
        glowIn = clamp(-sdPx / bevW, 0.0, 1.0);
    } else if (uUsePill > 0.5) {
        sdPx = sdPillBox4(pillPx, halfPx, uRadii);
        dist = sdDistPill(pillPx, halfPx, uRadii, sdPx);
        // Bevel-anchored band + proxy-rounded normals (see decl): kinks sit
        // outside the band, direction fades to neutral with depth anyway.
        if (-sdPx < nReach && (uRimLight > 0.5 || abs(uGlowW) > 0.001 || abs(uGlowB) > 0.001 || meshReliefOn)) {
            vec4 pr = max(uRadii, vec4(bevW));
            float tgx = sdPillBox4(pillPx + vec2(1.0, 0.0), halfPx, pr) - sdPillBox4(pillPx - vec2(1.0, 0.0), halfPx, pr);
            float tgy = sdPillBox4(pillPx + vec2(0.0, 1.0), halfPx, pr) - sdPillBox4(pillPx - vec2(0.0, 1.0), halfPx, pr);
            glowN = vec2(tgx, tgy) / max(length(vec2(tgx, tgy)), 1e-4);
        }
        glowIn = clamp(-sdPx / bevW, 0.0, 1.0);
    } else {
        vec2 p_super = (uv - vec2(0.5)) * 2.0;
        sdPx = sdSuperellipse(p_super, uPower, 1.0) * min(halfPx.x, halfPx.y);
        p_super *= vec2(3.5) / vec2(max(uShape.x, 0.1), max(uShape.y, 0.1));
        float sdS = sdSuperellipse(p_super, uPower, 1.0);
        if (sdS > 0.0)
            discard;
        dist = clamp(-sdS, 0.0, 2.0);
        // sdPx here is the unscaled silhouette-true field (px); super field
        // has no medial kinks except the masked-out center, so no proxy.
        if (-sdPx < nReach && (uRimLight > 0.5 || abs(uGlowW) > 0.001 || abs(uGlowB) > 0.001 || meshReliefOn)) {
            float sse = 3.0 / max(min(uBox.x, uBox.y), 1.0);
            vec2 pSup0 = (uv - vec2(0.5)) * 2.0;
            float sgx = sdSuperellipse(pSup0 + vec2(sse, 0.0), uPower, 1.0) - sdSuperellipse(pSup0 - vec2(sse, 0.0), uPower, 1.0);
            float sgy = sdSuperellipse(pSup0 + vec2(0.0, sse), uPower, 1.0) - sdSuperellipse(pSup0 - vec2(0.0, sse), uPower, 1.0);
            glowN = vec2(sgx, sgy) / max(length(vec2(sgx, sgy)), 1e-4);
        }
        glowIn = clamp(-sdPx / bevW, 0.0, 1.0);
    }
#endif
#ifndef LG_WINDOW
    // Notch flare shoulders (bar tabs): concave fillets, NOT convex discs.
    // Proof from the BarFlare path (start (F,F) -> CCW arc -> (0,0) -> line
    // (F,0) -> close): the arc meets the top edge horizontally and the tab
    // side vertically — tangent-smooth at both ends. Only an arc centered on
    // the flare box's OUTER-BOTTOM corner does that; a disc around the tab
    // corner would hit both edges perpendicularly (cusps) and bulge outward.
    // Fillet region = flare box INTERSECT outside-of-disc(center outer-bottom
    // corner), unioned into the silhouette. Same capture and quad as the tab,
    // so the background stays perfectly uniform. 0 size disables (1e9
    // sentinel keeps min()/max() exact no-ops).
    {
        float sdFl = sdFlareU(pillPx, halfPx, uFlare);
        sdPx = min(sdPx, sdFl);
        // Lens field: HARD max, deliberately. A polynomial smooth-min dips
        // below both inputs; near the fillet boundary that drags dist
        // negative, swinging refract 0.74 -> 0.47 — a ~20px warp line along
        // the tie curve (measured with the live A/B/C/D/FPower). The hard
        // union keeps displacement VALUES continuous (only the gradient
        // kinks: harmless for refraction, but directional shading gets its
        // normals from the sminN-rounded union below).
        //
        // The lens reads the ORIGINAL (non-overlapped) flare: the joined
        // box used for the silhouette would stand a straight edge inside
        // the tab and raise dist along it, lighting a wide bevel band where
        // the shoulder meets the side. Here the field stays on the real arc.
        float rMaxF = max(min(uBox.x, uBox.y) * 0.5, 1.0);
        dist = max(dist, clamp(-sdFlareOnly(pillPx, halfPx, uFlare) / rMaxF, 0.0, 1.0));
        // Glow normals/mask must see the FINAL silhouette (pill ∪ flares).
        // They were finite-differenced from the pill alone above, so inside
        // the fillets glowIn stayed ~0 and glowN pointed pill-ward — a
        // highlight seam along the tie curve. Re-difference the unioned
        // field when flares are live (proxy radii, same as above). Normals
        // use a ROUNDED union (sminN, k=3px): the hard union's interior
        // medial ridge flips the gradient direction, creasing any
        // directional shading along a line from the joint into the tab.
        // Values (sdPx, dist, masks) stay on the exact union, so refraction
        // and coverage never move — only the light direction relaxes.
        if (-sdPx < nReach && uUsePill > 0.5 && (uFlare.x > 0.01 || uFlare.y > 0.01)) {
            vec4 prF = max(uRadii, vec4(bevW));
            float kR = 3.0;
            float sXp = sminN(sdPillBox4(pillPx + vec2(1.0, 0.0), halfPx, prF), sdFlareU(pillPx + vec2(1.0, 0.0), halfPx, uFlare), kR);
            float sXn = sminN(sdPillBox4(pillPx - vec2(1.0, 0.0), halfPx, prF), sdFlareU(pillPx - vec2(1.0, 0.0), halfPx, uFlare), kR);
            float sYp = sminN(sdPillBox4(pillPx + vec2(0.0, 1.0), halfPx, prF), sdFlareU(pillPx + vec2(0.0, 1.0), halfPx, uFlare), kR);
            float sYn = sminN(sdPillBox4(pillPx - vec2(0.0, 1.0), halfPx, prF), sdFlareU(pillPx - vec2(0.0, 1.0), halfPx, uFlare), kR);
            vec2 gF = vec2(sXp - sXn, sYp - sYn);
            glowN = gF / max(length(gF), 1e-4);
            glowIn = clamp(-sdPx / bevW, 0.0, 1.0);
        }
    }
#endif // LG_WINDOW
#ifndef LG_WINDOW
    // Pill interior fast path: same proof as the window one. Beyond `edgePx`
    // the lens is numerically identity (dist > 0.35 * rMax makes the
    // refraction offset sub-texel), the rim/glow are edge-masked to zero, the
    // shadow is gated by pillA, and the bevel trio has saturated. Only the
    // blurred backdrop, tint, dither and the top sheen remain. Large widget
    // cards are ~30% interior; this cuts their per-pixel cost ~2.3x there.
    {
        float rMaxFast = max(min(uBox.x, uBox.y) * 0.5, 1.0);
        if (sdPx < -max(edgePx, rMaxFast * 0.35)) {
            vec2 ditherFast = vec2(hash(gl_FragCoord.xy * 0.009) - 0.5,
                                   hash(gl_FragCoord.xy * 0.011 + vec2(7.0, 13.0)) - 0.5)
                            * 0.6 * uTexel;
            vec4 bg = texture(uBlur, clamp(uCapOrigin + uv * uCapScale + ditherFast, vec2(0.001), vec2(0.999)));
            if (bg.a < 0.01) {
                bg = vec4(uBaseColor, 1.0);
            } else {
                float tint = clamp(uOpacity, 0.0, 1.0);
                bg.rgb = mix(bg.rgb, uBaseColor, tint);
                bg.a = 1.0;
            }
            if (uNoise > 0.0005) {
                vec3 n = vec3(hash12(gl_FragCoord.xy * 0.009) - 0.5,
                              hash12(gl_FragCoord.xy * 0.013 + vec2(17.0, 31.0)) - 0.5,
                              hash12(gl_FragCoord.xy * 0.011 + vec2(43.0, 7.0)) - 0.5);
                bg.rgb += n * uNoise * 3.5;
            }
            float nDitherFast = (hash(gl_FragCoord.xy * 0.007) - 0.5) * 0.015;
            bg.rgb += vec3(nDitherFast);
            if (abs(uGlowB) > 0.001)
                bg.rgb *= 1.0 + uGlowB;
            float top = 1.0 - smoothstep(0.0, 0.60, uv.y);
            bg.rgb = overlay(bg.rgb, clamp(vec3(0.5) + vec3(top * 0.20) * 0.5, 0.0, 1.0));
            bg.rgb = clamp(bg.rgb, 0.0, 1.0);
            bg.rgb = surfaceMesh(bg.rgb, uv);
            fragColor = vec4(bg.rgb, 1.0);
            return;
        }
    }
#endif // LG_WINDOW
    float pillA = 1.0 - smoothstep(-1.0, 1.0, sdPx);
#ifndef LG_WINDOW
    // PERF (over-rim): interior pixels have rimA~0 (transparent) but would
    // still pay the full glass ALU below. Early-discard using sdPx alone:
    // rimT3>=8 => rimA==0 (see tail). Saves ~95% of over-rim fragments on
    // large windows (band-only vs fullscreen shading). Under-glass never
    // discards here (full pane visible).
    if (uOverRim > 0.5) {
        float rimT3early = clamp(-sdPx / max(bevW / 3.0, 1e-3), 0.0, 9.0);
        if (rimT3early >= 8.0)
            discard;
    }
#endif

#if defined(LG_WINDOW) || defined(LG_LAYER_MESH)
    // Meander relief on the glass surface. s runs along the edge (tangent of
    // the SDF normal), t runs 0..1 from the silhouette into the band. The
    // heightfield changes the lens depth and the rim normal; it is not drawn
    // as a separate object.
    float meshHVal = 0.0;
    float meshHoleVal = 0.0;
    float meshHoleCut = 0.0;
    float meshWallVal = 0.0;
    float meshMask = 0.0;
    float meshTotH = 0.0;
    vec2  meshGrad = vec2(0.0);
    vec3  meshN3 = vec3(0.0, 0.0, 1.0);
    if (meshReliefOn && sdPx < 0.5 && -sdPx < uMeshBand * 2.0) {
        // Fade across the full width the two bands used to occupy: strongest
        // right at the silhouette, dissolving smoothly to nothing at 2 bands.
        float band = max(uMeshBand, 1.0) * 2.0;
        float t = clamp(-sdPx / band, 0.0, 1.0);
        float s = dot(pillPx, vec2(-glowN.y, glowN.x));
        float P = max(uMeshPeriod, 8.0);
        float hw = max(uMeshWidth, 0.75);
        vec2  vdir = normalize(uMeshView + vec2(1e-4));
        // Oblique camera: shift the relief by the local height along the
        // view direction. The shift is extrude * tan(elevation), so a low
        // angle leans less while a thicker extrusion still shows a tall side.
        float bevelAmp = clamp(uMeshBevel, 0.0, 2.0);
        // Only the pattern takes the oblique-camera shift; the molding is a
        // fixed substrate, so parallax must not warp its cross-section.
        float h0 = meshH(s, t, P, band, hw);
        float sx = s + vdir.x * h0 * uMeshShear;
        float tx = t + vdir.y * h0 * uMeshShear / band;
        meshHVal  = meshH(sx, tx, P, band, hw);
        if (uMeshHoles > 0.5) {
            float holeBase = meshHole(sx, tx, P, band, hw);
            // Sample the same cut from the far side of the slab. The strip
            // where the top is open but the back is glass is the visible
            // wall thickness; the deep interior is the actual hole.
            float bxs = sx - vdir.x * uMeshShear;
            float bxt = tx - vdir.y * uMeshShear / band;
            float holeBack = meshHole(bxs, bxt, P, band, hw);
            meshHoleVal = holeBase;
            meshWallVal = clamp(holeBase - holeBack, 0.0, 1.0);
            meshHoleCut = holeBase * holeBack;
        }
        float hs = meshH(sx + 1.0, tx, P, band, hw) - meshH(sx - 1.0, tx, P, band, hw);
        float ht = meshH(sx, tx + 1.0 / band, P, band, hw) - meshH(sx, tx - 1.0 / band, P, band, hw);
        // Both differences span 2 px, so *0.5 is the per-px slope. The old t
        // term divided by `band` a second time, which flattened the relief
        // across the band by ~band times (it only shaded along the edge).
        vec2 patGrad = vec2(-glowN.y, glowN.x) * (hs * 0.5) + (-glowN) * (ht * 0.5);
        // Flat bevel: the slope lives only in the two narrow chamfers, so the
        // wide plateau keeps zero cross-band slope and stays a flat surface.
        float bH    = meshBevelH(t) * bevelAmp;
        float bGrad = (meshBevelH(t + 1.0 / band) - meshBevelH(t - 1.0 / band)) * 0.5 * bevelAmp;
        float thick = max(uMeshExtrude, 1.0);
        // Soft fade over the whole two-band width: full at the silhouette,
        // long smoothstep to zero at the inner edge (no hard band edge).
        meshMask = smoothstep(0.0, 0.02, t) * (1.0 - smoothstep(0.0, 1.0, t));
        // Halve-able overall pattern strength: scales the height, the normal,
        // and (through them) the shading, refraction and rim modulation, on
        // both bands.
        meshHVal *= meshMask * uPatternIntensity;
        meshTotH = bH + meshHVal * 0.60;
        meshGrad = patGrad * (meshMask * uPatternIntensity) + (-glowN) * bGrad;
        // Continuous surface normal from the smooth heightfield. The same
        // normal drives the orthographic refraction and the shading.
        meshN3 = normalize(vec3(-meshGrad * thick * (0.35 * uMeshDepth), 1.0));
        // The lens field sees a raised ridge; the Apple rim sees its bevel.
        dist += meshTotH * 0.030 * thick * uMeshDepth;
        glowN = normalize(glowN + meshGrad * (0.080 * thick * uMeshDepth));
    }
#endif

    float fx = clamp(f_func(dist), 0.0, 2.0);
    // PERF: pow(x,1)==x and pow(x,0.5)==sqrt fast paths. The defaults are
    // fPower=1 (old) and fPower=0.5 (current Lucid preset); both avoid a
    // transcendental per slow fragment.
    float refract;
    if (abs(uFPower - 1.0) < 0.001)
        refract = max(fx, 0.0001);
    else if (abs(uFPower - 0.5) < 0.001)
        refract = sqrt(max(fx, 0.0001));
    else
        refract = pow(max(fx, 0.0001), uFPower);
    vec2 p = (uv - vec2(0.5)) * 2.0;
    vec2 refractVec = p * (refract - 1.0) * 0.18;
    // Band-confined lens (windows): refraction lives in the glow band
    // (bevW) so the interior stays clean frosted glass. CA derives from
    // refractVec, so it follows automatically. Pills keep the full field.
    float lensMask = 1.0 - smoothstep(0.0, 1.0, clamp(-sdPx / bevW, 0.0, 1.0));
#ifdef LG_WINDOW
    refractVec *= lensMask;
#else
    refractVec *= mix(1.0, lensMask, uLensBand);
#endif
#if defined(LG_WINDOW) || defined(LG_LAYER_MESH)
    if (meshReliefOn && meshMask > 0.001) {
        // Orthographic refraction through the local glass normal. This
        // replaces the body's radial lens in the relief band, so the pattern
        // bends the backdrop like a real slab instead of looking like a
        // perspective camera.
        // Manual Snell refraction: the local variable `refract` shadows the
        // GLSL built-in of the same name.
        vec3  I3 = vec3(0.0, 0.0, -1.0);
        float eta = 1.0 / 1.5;
        float ci = dot(meshN3, I3);
        float kk = 1.0 - eta * eta * (1.0 - ci * ci);
        vec3  T3 = kk < 0.0 ? vec3(0.0) : eta * I3 - (eta * ci + sqrt(kk)) * meshN3;
        vec2 meshRefr = T3.xy * (max(uMeshExtrude, 1.0) * 0.008 * uMeshRefract);
#ifdef LG_WINDOW
        // The window interior is flat frosted glass, so the relief local
        // normal replaces the radial lens inside the band.
        refractVec = mix(refractVec, meshRefr, meshMask * 0.85);
#else
        // Pills keep their full-field radial lens; the relief adds a local
        // glass bend on top instead of cancelling the pill's own refraction.
        refractVec += meshRefr * meshMask * 0.85;
#endif
    }
#endif

    // Pill-uv + refraction -> capture-uv. One mapping serves both textures
    // because the blur pyramid covers exactly the captured region.
    // (QML: refractVec * boxSize/screenSize; here uCapScale == uBox/uCapture.)
    vec2 sampleUV = uCapOrigin + uv * uCapScale + refractVec * uCapScale;
    sampleUV = clamp(sampleUV, vec2(0.001), vec2(0.999));

    // Sub-texel dither against banding (matches the QML original).
    vec2 dither = vec2(hash(gl_FragCoord.xy * 0.009) - 0.5, hash(gl_FragCoord.xy * 0.011 + vec2(7.0, 13.0)) - 0.5) * 0.6 * uTexel;
    vec2 buv = clamp(sampleUV + dither, vec2(0.001), vec2(0.999));
    vec4 bg = texture(uBlur, buv);
#ifndef LG_WINDOW
    // Over-rim progressive content blur (window edge overlay only, never the
    // regular pass): sharp at the true edge, ramping to the fixed r=3 /
    // 2-iteration chain at the band end. Normalized by bevW — the same width
    // that confines rimA — so the overlay's own band sets the ramp; no extra
    // width detection needed. uBlur already holds the r3 chain here.
    if (uRimBlur > 0.5) {
        // Over-rim frosted edge runs at 1/6 the bevel band width; the shared
        // bevW stays untouched (lens, glow and pill paths all key off it).
        float rimW = bevW / 6.0;
        float rimT = clamp(-sdPx / rimW, 0.0, 1.0);
        vec3 sharpC = texture(uSharp, buv).rgb;
        // Blend-mode composite (overlay, reusing the trio's overlay()):
        // content keeps its contrast at the extremes (readable) while the
        // frost tints the midtones — instead of normal-alpha cover, which
        // frosted text illegible. Sharp at the true edge, blending in with
        // depth like before. Glow below is untouched by design.
        bg.rgb = mix(sharpC, overlay(sharpC, bg.rgb), smoothstep(0.0, 0.3, rimT));
    }
#endif
    // Chromatic aberration: R/B sampled slightly apart along the refraction
    // vector (prism look), each tap itself box-blurred 2px (±1 and ±2 texel
    // ring) so the fringes stay soft. The separation scales with the
    // refraction vector, so it lives at the edges and vanishes at the
    // center — no whole-area hue shift (removed: it tinted flat regions).
    // NOTE: all three channels get the same box-blur below. Averaging only
    // R/B while keeping a sharp center-tap green turns white edges green
    // ((0.5, 1.0, 0.5) wherever dark neighbors dilute R/B), most visible
    // over high-contrast window content in the over-rim band.
    vec2 caVec = refractVec * uCapScale * (0.175 * uCA);
    // PERF: skip the 24-tap CA box when disabled (uCA~0) or when the
    // separation is sub-texel (interior pixels where refract~1). Saves 92%
    // of texture bandwidth there. ca=0 is now truly free (was 24 taps).
    // When skipped, rC/gC/bC track the center tap so the detail term below
    // sees zero contrast (detail==0, no visual change vs old box-at-0).
    float rC = bg.r, gC = bg.g, bC = bg.b;
    bool doCA = (uCA > 0.001) && (dot(caVec, caVec) > 2.5e-7);
    if (doCA) {
    vec2 tx = vec2(uTexel.x, 0.0);
    vec2 ty = vec2(0.0, uTexel.y);
    vec2 rUv = clamp(buv + caVec, vec2(0.001), vec2(0.999));
    vec2 bUv = clamp(buv - caVec, vec2(0.001), vec2(0.999));
    rC = (texture(uBlur, clamp(rUv + tx, vec2(0.001), vec2(0.999))).r + texture(uBlur, clamp(rUv - tx, vec2(0.001), vec2(0.999))).r
                + texture(uBlur, clamp(rUv + ty, vec2(0.001), vec2(0.999))).r + texture(uBlur, clamp(rUv - ty, vec2(0.001), vec2(0.999))).r
                + texture(uBlur, clamp(rUv + tx * 2.0, vec2(0.001), vec2(0.999))).r
                + texture(uBlur, clamp(rUv - tx * 2.0, vec2(0.001), vec2(0.999))).r
                + texture(uBlur, clamp(rUv + ty * 2.0, vec2(0.001), vec2(0.999))).r
                + texture(uBlur, clamp(rUv - ty * 2.0, vec2(0.001), vec2(0.999))).r)
               * 0.125;
    bC = (texture(uBlur, clamp(bUv + tx, vec2(0.001), vec2(0.999))).b + texture(uBlur, clamp(bUv - tx, vec2(0.001), vec2(0.999))).b
                + texture(uBlur, clamp(bUv + ty, vec2(0.001), vec2(0.999))).b + texture(uBlur, clamp(bUv - ty, vec2(0.001), vec2(0.999))).b
                + texture(uBlur, clamp(bUv + tx * 2.0, vec2(0.001), vec2(0.999))).b
                + texture(uBlur, clamp(bUv - tx * 2.0, vec2(0.001), vec2(0.999))).b
                + texture(uBlur, clamp(bUv + ty * 2.0, vec2(0.001), vec2(0.999))).b
                + texture(uBlur, clamp(bUv - ty * 2.0, vec2(0.001), vec2(0.999))).b)
               * 0.125;
    // Green gets the identical box (centered, unshifted: luminance anchor).
    gC = (texture(uBlur, clamp(buv + tx, vec2(0.001), vec2(0.999))).g + texture(uBlur, clamp(buv - tx, vec2(0.001), vec2(0.999))).g
                + texture(uBlur, clamp(buv + ty, vec2(0.001), vec2(0.999))).g + texture(uBlur, clamp(buv - ty, vec2(0.001), vec2(0.999))).g
                + texture(uBlur, clamp(buv + tx * 2.0, vec2(0.001), vec2(0.999))).g
                + texture(uBlur, clamp(buv - tx * 2.0, vec2(0.001), vec2(0.999))).g
                + texture(uBlur, clamp(buv + ty * 2.0, vec2(0.001), vec2(0.999))).g
                + texture(uBlur, clamp(buv - ty * 2.0, vec2(0.001), vec2(0.999))).g)
               * 0.125;
    bg.rgb = vec3(rC, gC, bC);
    // Slight hue shift with the fringes (reds toward orange via green,
    // cyans toward blue by pulling green where blue dominates). Edge-bound
    // like the taps (scaled by uCA), never a whole-area tint.
    bg.g = mix(bg.g, bg.r, 0.10 * uCA);
    bg.g *= 1.0 - 0.10 * uCA * clamp(bg.b - bg.r, 0.0, 1.0);
    }
    float nDither = (hash(gl_FragCoord.xy * 0.007) - 0.5) * 0.015;
    bg.rgb += vec3(nDither);

    vec3 rimBase = (bg.a < 0.01) ? uBaseColor : bg.rgb;
    if (bg.a < 0.01) {
        bg = vec4(uBaseColor, 1.0);
    } else {
        // Linear tint coverage: the slider value is the opacity, not a
        // 0.28-scaled hint plus a knee above 0.82.
        float tint = clamp(uOpacity, 0.0, 1.0);
        // Detail-preserving tint: where the backdrop carries distinct shapes
        // (high local contrast between the CA box average and the center
        // tap), keep the sharp backdrop and skip the frost instead of
        // washing it out. Content-adaptive, so dark and light modes need no
        // separate handling; the tint color itself already follows matugen.
        // PERF: with detail_preserve=0 (current preset) the contrast math is
        // dead; skip the luma dots/clamp/multiply entirely.
        float detail = 0.0;
        if (uDetail > 0.0005) {
            float lumC = dot(bg.rgb, vec3(0.299, 0.587, 0.114));
            float lumN = dot(vec3(rC, gC, bC), vec3(0.299, 0.587, 0.114));
            detail = clamp(abs(lumC - lumN) * 2.5, 0.0, 1.0) * uDetail;
        }
        bg = mix(bg, vec4(uBaseColor, 1.0), tint * (1.0 - detail));
        bg.a = 1.0;
    }
    bg.rgb = surfaceMesh(bg.rgb, uv);

#if defined(LG_WINDOW) || defined(LG_LAYER_MESH)
    if (meshReliefOn && sdPx < 0.5 && -sdPx < uMeshBand * 2.0) {
        // Orthographic glass shading. The view is fixed at (0,0,1); no
        // camera yaw/elevation enters here. The smooth heightfield normal
        // gives soft, continuous bends, with broad specular and Fresnel
        // reflection instead of hard facet highlights.
        vec3 n3 = meshN3;
        vec3 v3 = vec3(0.0, 0.0, 1.0);
        vec3 l3 = normalize(vec3(-0.55, -0.55, 0.63));
        // A dimmer counter-light keeps the far side of the bevel from going
        // black, so the moulding reads as a volume from every edge direction.
        vec3 l3b = normalize(vec3(0.42, 0.30, 0.86));
        float ndl = max(dot(n3, l3), 0.0);
        float ndl2 = max(dot(n3, l3b), 0.0);
        float fres = pow(1.0 - max(dot(n3, v3), 0.0), 5.0);
        vec3 shaded = bg.rgb;
        // Reference every light term to a flat normal (n = +Z). The pane
        // outside the band is not passed through this block, so a flat
        // surface must come out unchanged instead of picking up the fill
        // light's constant lift (which read as a brighter border).
        float diff  = mix(0.70, 1.18, ndl) * mix(0.92, 1.06, ndl2);
        float diff0 = mix(0.70, 1.18, l3.z) * mix(0.92, 1.06, l3b.z);
        shaded *= diff / diff0;
        // No painted cavity/drop shadow: depth comes from the surface normal
        // and the Fresnel/specular terms, not from an occlusion term.
        // Specular anti-aliasing: where the normal changes quickly per pixel
        // (minified detail) widen the lobe instead of firing single-pixel
        // glints, which is what makes relief read as "brittle".
        float rough = clamp(length(fwidth(n3)) * 3.5, 0.0, 1.0);
        // Wide soft gloss rolling over the bevel plus a tight crest catch.
        vec3 h3 = normalize(l3 + v3);
        float ndh = max(dot(n3, h3), 0.0);
        float specBroad = pow(ndh, mix(7.0, 3.0, rough)) * mix(0.10, 0.07, rough);
        float spec3 = pow(ndh, mix(30.0, 7.0, rough)) * mix(0.26, 0.10, rough);
        // Subtract the flat-normal gloss baseline too, so the plateau does
        // not carry a constant specular sheen the rest of the glass lacks.
        float baseBroad = pow(h3.z, mix(7.0, 3.0, rough)) * mix(0.10, 0.07, rough);
        float base3 = pow(h3.z, mix(30.0, 7.0, rough)) * mix(0.26, 0.10, rough);
        shaded += vec3(0.95, 0.97, 1.0) * (specBroad - baseBroad)
                + vec3(1.0, 0.96, 0.90) * (spec3 - base3);
        shaded += bg.rgb * fres * 0.34 + vec3(0.040) * fres;
        // No height-based brightening: the flat plateau must read from the
        // lighting/Fresnel/specular response alone, not an added ambient lift.
        // Cut-out side wall (other patterns only; whiskey uses solid glass).
        if (uMeshHoles > 0.5) {
            float wall = meshWallVal;
            shaded = mix(shaded, shaded * 0.72 + vec3(0.10, 0.12, 0.14), wall * 0.65);
            shaded += vec3(0.85, 0.92, 1.0) * wall * 0.12;
        }
        bg.rgb = mix(bg.rgb, shaded, meshMask);
    }
#endif

    vec3 n = vec3(0.0);
    // PERF: 3x sin() for film grain — skip entirely when uNoise~0 (prefs
    // default 0). Was 3 transcendentals per fragment for invisible output.
    if (uNoise > 0.0005) {
        n = vec3(rand(gl_FragCoord.xy * 0.009) - 0.5, rand(gl_FragCoord.xy * 0.013 + vec2(17.0, 31.0)) - 0.5,
                 rand(gl_FragCoord.xy * 0.011 + vec2(43.0, 7.0)) - 0.5);
        bg.rgb += n * uNoise * 3.5;
    }

    // Bipolar diagonal bevel glow: |sin| gives two identical poles with a
    // true-zero node between them; +PI/4 puts the axis, sign flipped for -45deg on the diagonal.
    // Direction fades to neutral with depth (kdir), mask keeps the slider
    // ramp (defaults peak 0.5 at the rim, zero at the band edge).
    // Layer 1 (multiplicative, kept) + layer 2 (plain white additive, 33%).
    // PERF: atan+sin per fragment — skip entirely when weight~0 and bias~0
    // (was still shading + additive highlight even with weight 0).
    if (abs(uGlowW) > 0.001 || abs(uGlowB) > 0.001) {
    float graw = abs(sin(atan(glowN.y, glowN.x) - 0.5 - 0.4363323129));
    // Narrow the bright caps so the non-glowing remainder dominates (~3-4x
    // area): soft threshold with peak-preserving rescale, eased so no hard
    // isoline appears at the cut.
    float gcap = clamp((graw - uGlowT) / max(1.0 - uGlowT, 1e-3), 0.0, 1.0);
    gcap = gcap * gcap * (3.0 - 2.0 * gcap);
    float kdir = 1.0 - smoothstep(0.0, 1.0, glowIn);
    float g = mix(0.0, gcap, kdir);
    float edgeMask = 1.0 - smoothstep(uGlowE1, uGlowE0, glowIn * 0.5);
    float glow = g * uGlowW * edgeMask + 1.0 + uGlowB;
    bg.rgb *= glow;
    bg.rgb += vec3(1.0) * (g * edgeMask) * 0.33;
    } // end glow early-out (weight~0 && bias~0: identity, no highlight)

    // Log-curved edge widths: small pills get relatively generous rims that
    // stop growing on large ones. Steep early rise + low ceiling: 35px->~10,
    // 200px->~14, 560px->~17 (a pure log from zero starves small pills).
    // x3 softness on the whole bevel trio (sheen/rim/inner shade): the dark
    // inner shade reads as a contour offset from the edge, so all three
    // widen together to keep the material coherent.
    float rMaxPx = max(min(uBox.x, uBox.y) * 0.5, 1.0);
    // x9.0 softness (was x3.0, then x4.5): the top/rim/edge trio below all
    // derive from this one width, so the whole bevel relaxes together.
    // (edgePx is precomputed near the top, before the interior fast path.)
    float distPx = dist * rMaxPx;
    // The three static glass components — top-down sheen, outer bevel, inner
    // shade — composited as ONE overlay layer (0.5 = neutral). Same masks and
    // relative strengths as the old add/subtract math; overlay lifts/deepens
    // around the backdrop instead of flattening toward white/black, so the
    // coefficients are doubled (at midtones overlay moves half as far per
    // unit blend: base + t*0.5 at base 0.5).
    // The top term keeps the original depth-based `refract` fade near the
    // edge but relaxes it to 1 at the fast-path boundary (edgePx). The window
    // fast path has no lens term there, so a hard `* refract` left a visible
    // rectangle exactly where the two paths met.
    float topRefr = mix(1.0, refract, 1.0 - smoothstep(edgePx * 0.8, edgePx, distPx));
    float top = smoothstep(0.0, edgePx * 0.8, distPx) * (1.0 - smoothstep(0.0, 0.60, uv.y)) * topRefr;
    float rim = smoothstep(0.0, edgePx * 0.15, distPx) - smoothstep(edgePx * 0.15, edgePx * 0.5, distPx);
    float edge = smoothstep(0.0, edgePx * 0.5, distPx) - smoothstep(edgePx * 0.5, edgePx * 1.0, distPx);
    float hi = top * 0.20 + rim * 0.10 * refract;
    // DIAGNOSTIC: inner-shade gain at 10% (0.0054 vs 0.054) — if the dark
    // offset contour fades, this band is the culprit; restore after.
    float lo = edge * 0.0054 * (1.0 - refract * 0.5);
    bg.rgb = overlay(bg.rgb, clamp(vec3(0.5) + vec3(hi - lo) * 0.5, 0.0, 1.0));
    bg.rgb = clamp(bg.rgb, 0.0, 1.0);
    // Apple Liquid Glass rim light on the glass body itself. Same formula as
    // the window-border ring (ring.frag): a crisp hairline at the silhouette,
    // two opposite simulated sources (uRimAngle + its opposite) lighting the
    // facing edges with splay around the flanks, each fading along the edge.
    // The highlight is a saturated, brightened copy of the glass colour
    // (CoreAnimation's vibrantColorMatrix), not a fixed white stroke.
    // Placed after the tint mix so the edge light survives opacity=1.
    if (uRimLight > 0.5 && -sdPx < nReach) {
        float rimW = max(uRimWidth, 0.75);
        float edgeDistPx = max(-sdPx, 0.0);
        // Sit the hairline just inside the silhouette: the exact edge pixel is
        // antialiased (pillA ~ 0.5), so a rim centred on it would be halved
        // into the backdrop. Apple's line is on the glass, not on its AA edge.
        float rimInset = max(rimW * 0.35, 0.5);
        edgeDistPx = max(edgeDistPx - rimInset, 0.0);
        float hair = exp(-edgeDistPx / max(rimW * 0.45, 0.5));
        float core = exp(-edgeDistPx / rimW);
        float veil = exp(-edgeDistPx / max(rimW * 2.0, 1.0));

        float ang = radians(uRimAngle);
        // Screen y grows down; negate sin so 90° means "light from above".
        vec2 Lxy = normalize(vec2(cos(ang), -sin(ang)));
        vec2 Lxy2 = -Lxy; // second simulated source: opposite corner
        float splay = clamp(uRimSplay, 0.0, 1.0);
        // Local sources: the highlight fades along each edge away from its
        // lit corner instead of running uniformly down the whole side.
        vec2 pn = (uv - vec2(0.5)) * 2.0;
        float fade1 = smoothstep(-0.10, 1.10, dot(pn, Lxy));
        float fade2 = smoothstep(-0.10, 1.10, dot(pn, Lxy2));

        float lum = dot(rimBase, vec3(0.3, 0.59, 0.11));
        vec3 vivid = clamp(vec3(lum) + (rimBase - vec3(lum)) * 2.2, 0.0, 1.0);
        // White floor so the rim stays visible on dark glass (terminal panes,
        // dark wallpaper) instead of disappearing into the tint.
        vec3 hiRim = mix(vivid * 1.45 + vec3(0.05), vec3(0.96), 0.32);

#if defined(LG_WINDOW) || defined(LG_LAYER_MESH)
        // A surface carrying the glass relief gets the rim on the relief
        // itself: the bevels/crests that face the rim source, across the
        // band. Other surfaces keep the original silhouette hairline.
        bool meshRim = meshReliefOn;
        if (meshRim) {
            vec2  nxy = normalize(meshN3.xy + vec2(1e-5));
            float lit1m = max(dot(nxy, Lxy), 0.0);
            float lit2m = max(dot(nxy, Lxy2), 0.0);
            float dirM = max(lit1m * fade1, lit2m * fade2);
            float slope = clamp(1.0 - meshN3.z, 0.0, 1.0);
            float slopeAA = fwidth(slope) * 1.5;
            float crest = smoothstep(0.02 - slopeAA, 0.32 + slopeAA, slope) * (0.20 + 0.80 * dirM);
            crest += smoothstep(0.70, 0.98, meshHVal) * 0.09 * (0.5 + 0.5 * dirM);
            float meshA = clamp(crest * uRimStrength * 1.20 * meshMask, 0.0, 1.0);
            bg.rgb = mix(bg.rgb, hiRim, meshA);
        }
#endif
        {
            // The original Apple rim always runs around the silhouette,
            // including on mesh/pattern surfaces. The mesh branch above is
            // an extra highlight on the relief; it never replaces this rim.
            vec2 rn = glowN;
            // Apple lights glass from two opposite corners (top-left key +
            // bottom-right fill). max() lights both facing edges and leaves the
            // top-right / bottom-left flanks at the splay level.
            float lit1 = splay + (1.0 - splay) * max(dot(rn, Lxy), 0.0) * max(dot(rn, Lxy), 0.0);
            float lit2 = splay + (1.0 - splay) * max(dot(rn, Lxy2), 0.0) * max(dot(rn, Lxy2), 0.0);
            float dir = max(lit1 * fade1, lit2 * fade2);
            float rimShape = hair * 0.62 + core * 0.24 + veil * 0.08;
            float rimA = clamp(rimShape * dir * uRimStrength * 1.5, 0.0, 1.0);
            bg.rgb = mix(bg.rgb, hiRim, rimA);

            // Inner bevel shade just behind the hairline (deeper on the shaded
            // side), completing the lit-rim / dark-inner-edge pair.
            float shadeIn = smoothstep(rimW * 0.25, rimW * 1.0, edgeDistPx)
                          * (1.0 - smoothstep(rimW * 1.5, rimW * 4.0, edgeDistPx));
            float shadeA = shadeIn * clamp(uRimShade, 0.0, 1.0)
                         * (0.30 + 0.70 * (1.0 - clamp(dir, 0.0, 1.0)));
            bg.rgb *= 1.0 - shadeA;
            bg.rgb = clamp(bg.rgb, 0.0, 1.0);
        }
    }

    // Drop shadow, cast by the same shape (offset down by default). Mixed
    // under the glass so pills float; replaces the QML MultiEffect shadows,
    // which would blob around glyphs once the QML background is transparent.
    //
    // Deliberately CIRCULAR (legacy SDFs), not squircle: the superellipse
    // corner approximation underestimates far-field distance, which
    // compresses the exp falloff outward until it hits the draw-quad edge
    // with visible alpha - a hard cutoff. A 50px+ blur cannot resolve
    // circle-vs-squircle anyway, so the shadow keeps the exact SDF while
    // the silhouette, glow and refraction stay squircle.
    // PERF: skip SDF+exp when shadow effectively off (alpha~0), and when the
    // pixel is fully inside the pill (pillA == 1): the final mix uses the
    // shadow only through (1 - pillA), so it is exactly zero there. Pills
    // are mostly interior, so this removes the shadow SDF/exp from most of
    // their fragments.
    float shA = 0.0;
    float sdS = 1e9;
    if (uShadowA > 0.003 && pillA < 0.999) {
#ifdef LG_WINDOW
    sdS = sdPillBox4(pillPx - uShadowOff, halfPx, uRadii);
#else
    sdS = uUnionOn > 0.5
        ? sdUnionPill(pillPx - uShadowOff, uUnionA, uUnionAR, uUnionB, uUnionBR, uUnionK)
        : sdRoundBox4(pillPx - uShadowOff, halfPx, uRadii);
#endif
#ifndef LG_WINDOW
    // Notch fillets cast with the tab (same union, shifted with the offset).
    {
        vec2 sp = pillPx - uShadowOff;
        float sdFlSh = sdFlareU(sp, halfPx, uFlare);
        sdS = min(sdS, sdFlSh);
    }
#endif
    // (superellipse widgets reuse the pill SDF for shadows — close enough that
    //  no widget uses it today; see README non-goals.)
    shA = exp(-max(sdS, 0.0) / max(uShadowBlur, 1.0)) * uShadowA;
    }
    vec3 col = mix(uShadowColor, bg.rgb, pillA);
    // Full-strength effects inside the pill: the output IS the processed
    // backdrop (blur + refraction + noise), never a blend with the raw
    // framebuffer. Only the TINT carries opacity (uOpacity in the mix
    // above); the opacity slider must never fade the effects themselves.
    // Over-rim mode (drawn on top of the window): no shadow. Alpha is a
    // PLATEAU across the band (edge AA aside): full from the edge to the
    // band end where the progressive blur reaches r3, then cut just past
    // it — so the frosted edge shows, and the interior stays clean content.
    // (An inward-decaying alpha hides the blurred pixels, leaving sharp +
    // CA fringe; a flat pillA leaks blur over the whole window.)
#ifdef LG_WINDOW
    // Under-glass windows are a full pane: interior alpha is opaque, the
    // shadow margin uses the SDF mask. No over-rim alpha plateau here.
    // uFade carries the window's open/close fade (and opacity rule) so the
    // glass is present from the first animation frame, fading with content.
    float a = clamp(shA * (1.0 - pillA) + pillA, 0.0, 1.0) * clamp(uFade, 0.0, 1.0);
#else
    float rimT2 = clamp(-sdPx / bevW, 0.0, 3.0);
    float rimA = (1.0 - smoothstep(0.0, 1.0, rimT2)) * pillA;
    // Long soft tail back to clean content (no hard inner edge), measured
    // in thirds of the bevel band like the ramp above: full through the
    // band end, feathered out to 8 band-thirds (double reach).
    float rimT3 = clamp(-sdPx / (bevW / 3.0), 0.0, 9.0);
    rimA = mix(rimA, (1.0 - smoothstep(1.0, 8.0, rimT3)) * pillA, uRimBlur);
    // Regular-window border effect runs at 25% overall opacity (over-rim
    // only — pills and under-glass take the unscaled branch).
    float a = mix(clamp(shA * (1.0 - pillA) + pillA, 0.0, 1.0), rimA * 0.25, uOverRim);
#endif
    // PERF: discard fully transparent fragments (shadow margin + over-rim
    // interior) to save blending + downstream compositing. No visual change
    // (alpha~0 was invisible anyway).
    if (uMaskOn != 0) {
        // Exact same hard circle as LauncherMask.qsb (which discards outside
        // radius): a feathered glass edge would leave a soft fringe the QML
        // content does not have, reading as a shape mismatch at the iris rim.
        vec2 maskPx = (uv - vec2(0.5)) * uBox;
        if (length(maskPx - uMaskCenter) > uMaskRadius)
            discard;
    }
#if defined(LG_WINDOW) || defined(LG_LAYER_MESH)
    if (meshReliefOn && uMeshHoles > 0.5)
        a *= 1.0 - meshHoleCut;
#endif
    if (a <= 0.003)
        discard;
    fragColor = vec4(col, a);
}
