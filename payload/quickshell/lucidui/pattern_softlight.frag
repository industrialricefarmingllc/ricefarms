// Surface grade and pattern composite.
//
// Two layers live in this shader:
//   1. a diagonal grade: white at the surface's top-left, black at its
//      bottom-right, transparent across the middle, soft-light blended;
//   2. the tinted pattern tile, sampled at its world scale.  softMix runs from
//      plain ink (full pattern weight) to full soft light (shading only).
//
// Source of truth is this .frag; the .qsb beside it is build output:
//   /usr/lib/qt6/bin/qsb --qt6 pattern_softlight.frag -o pattern_softlight.frag.qsb
//
// Uniforms come from PatternOverlay.qml: baseColor, strength, grade, tiles,
// itemSize, surfaceOffset, surfaceSize.

#version 440
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 baseColor;
    float strength;
    float grade;
    vec2 tiles;
    vec2 itemSize;
    vec2 surfaceOffset;
    vec2 surfaceSize;
    float specStrength;
    vec3 lightDir;
    vec2 texel;
    float softMix;
    vec4 radii;
    float rimStrength;
    float exponent;
    vec4 rimColor;
    vec2 screenOrigin;
    vec2 screenSize;
    float backdropReady;
    float frost;
};
layout(binding = 1) uniform sampler2D source;
layout(binding = 2) uniform sampler2D backdropTex;

// W3C soft-light, continuous at blend 0.5. The previous two-branch version
// jumped from base to sqrt(base) at 0.5, which read as a hard line once the
// gradient alpha lifted off zero near the middle.
vec3 softLight(vec3 base, vec3 blend) {
    vec3 d = mix(((16.0 * base - 16.0) * base + 4.0) * base,
                 sqrt(base),
                 step(vec3(0.25), base));
    return mix(base - (1.0 - 2.0 * blend) * base * (1.0 - base),
               base + (2.0 * blend - 1.0) * (d - base),
               step(vec3(0.5), blend));
}

// Squircle SDF copied from squircle/squircle_rect.frag so the rim follows the
// same superellipse the SquircleClip cuts. `n` comes from the shared smoothing:
// n = 2 + 4 * f (0.5 -> 4, the classic squircle).
float sdSquircleBox4(vec2 p, vec2 b, vec4 r, float n) {
    float rt = (p.x > 0.0) ? r.y : r.x;
    float rb = (p.x > 0.0) ? r.z : r.w;
    float rad = (p.y > 0.0) ? rb : rt;
    vec2 ap = abs(p);
    vec2 c = b - vec2(rad);
    if (rad > 0.01 && ap.x > c.x && ap.y > c.y) {
        if (n <= 2.001)
            return length(ap - c) - rad;
        vec2 q = (ap - c) / rad;
        return (pow(pow(q.x, n) + pow(q.y, n), 1.0 / n) - 1.0) * rad;
    }
    vec2 q2 = ap - b + vec2(rad);
    return min(max(q2.x, q2.y), 0.0) + length(max(q2, vec2(0.0))) - rad;
}

float cornerRadius(vec2 p, vec4 r) {
    float rt = (p.x > 0.0) ? r.y : r.x;
    float rb = (p.x > 0.0) ? r.z : r.w;
    return (p.y > 0.0) ? rb : rt;
}

// Rim over whatever the pattern pass produced. `rc` is the ambient tint plus
// the palette; the band adds light rather than darkening the surface.
vec4 withRim(vec3 c, float a, float aR, vec3 rc) {
    float ax = aR + a * (1.0 - aR);
    vec3 cx = (rc * aR + c * a * (1.0 - aR)) / max(ax, 0.0001);
    return vec4(cx * ax, ax);
}

void main() {
    vec3 base = baseColor.rgb;

    // Surface-local 0..1 coordinates, then the top-left -> bottom-right axis.
    vec2 p = (qt_TexCoord0 * itemSize - surfaceOffset) / max(surfaceSize, vec2(1.0));
    p = clamp(p, 0.0, 1.0);
    float g = clamp((p.x + p.y) * 0.5, 0.0, 1.0);
    // Continuous white -> black. The previous step() switched colour at g=0.5
    // and left a visible seam even where alpha was near zero.
    vec3 gcol = mix(vec3(1.0), vec3(0.0), g);
    float ga = grade * smoothstep(0.0, 0.5, abs(2.0 * g - 1.0));
    vec3 gres = softLight(base, gcol);

    // Rim band taken from lucidbar/shaders/liquidglass.frag, on the same
    // squircle SDF as the clip. The glass peaks at 0.02..0.06 of the corner
    // radius (a hairline), not a fixed pixel width. No lens top-sheen: content
    // cards are not glass volumes.
    vec2 px = (p - 0.5) * surfaceSize;
    vec2 halfBox = surfaceSize * 0.5;
    float sd = sdSquircleBox4(px, halfBox, radii, exponent);
    float cr = max(8.0, cornerRadius(px, radii));
    float inner = -sd;
    // Pixel footprint: feather the hairline by one fragment instead of
    // stepping it at a fixed distance (the old band read as stair-steps).
    float fw = clamp(fwidth(sd) * 0.6, 0.35, 1.4);
    float r0 = 0.02 * cr;
    float r1 = 0.06 * cr;
    float rim = smoothstep(r0 - fw, r0 + fw, inner) * (1.0 - smoothstep(r1 - fw, r1 + fw, inner));
    // Normal in the same y-down surface space as the SDF. dFdy() is window
    // space (y-up on GL), which lit the opposite diagonal.
    float e = clamp(fwidth(sd), 0.5, 1.5);
    float gx = sdSquircleBox4(px + vec2(e, 0.0), halfBox, radii, exponent) - sdSquircleBox4(px - vec2(e, 0.0), halfBox, radii, exponent);
    float gy = sdSquircleBox4(px + vec2(0.0, e), halfBox, radii, exponent) - sdSquircleBox4(px - vec2(0.0, e), halfBox, radii, exponent);
    vec2 en = normalize(vec2(gx, gy) + vec2(0.00001));
    // The glass bevel's two sources are fixed on the top-left/bottom-right
    // diagonal. Keep that axis for the rim; the pattern specular is the part
    // that follows the pointer.
    float rimAngle = -0.7853981634;
    float graw = abs(sin(atan(en.y, en.x) - rimAngle));
    // Narrow the bright caps like the plugin's glowT: the non-glowing rim
    // between the two poles should dominate.
    float gcap = clamp((graw - 0.5) / 0.5, 0.0, 1.0);
    gcap = gcap * gcap * (3.0 - 2.0 * gcap);
    float aR = clamp(rim * rimStrength * gcap, 0.0, 1.0);

    // Ambient rim colour: the blurred wallpaper at this surface's screen
    // position, nudged along the edge normal so it reads as a refraction.
    vec3 rimTint = mix(vec3(1.0), mix(base, rimColor.rgb, 0.55), 0.55);
    vec3 frostAmb = base;
    if (backdropReady > 0.5) {
        vec2 suv = (screenOrigin + p * surfaceSize + en * 1.5) / max(screenSize, vec2(1.0));
        vec3 amb = texture(backdropTex, clamp(suv, vec2(0.001), vec2(0.999))).rgb;
        // The baked soft-light wallpaper is intentionally dark; lift it back
        // to a highlight while keeping its hue.
        amb = clamp(amb * 2.2 + 0.35, 0.0, 1.0);
        rimTint = mix(rimTint, amb, 0.45);
        frostAmb = amb;
    }
    rimTint = max(rimTint, vec3(0.4));

    // The tile is premultiplied after upload; recover the ink colour so the
    // blend uses the pattern's colour rather than its coverage. The historical
    // glass frost (blur.frag, a 9-tap gaussian) is approximated here with a
    // small cross-tap blur, then the pattern is blended into the blurred
    // wallpaper colour.
    vec2 uv = fract(qt_TexCoord0 * tiles);
    vec2 ft = texel * (1.0 + frost * 4.5);
    vec4 tex = texture(source, uv) * 0.4;
    tex += texture(source, fract(uv + vec2(ft.x, 0.0))) * 0.15;
    tex += texture(source, fract(uv - vec2(ft.x, 0.0))) * 0.15;
    tex += texture(source, fract(uv + vec2(0.0, ft.y))) * 0.15;
    tex += texture(source, fract(uv - vec2(0.0, ft.y))) * 0.15;
    float a = tex.a * strength;
    if (a < 0.004) {
        fragColor = withRim(gres, ga, aR, rimTint);
        return;
    }
    vec3 ink = tex.rgb / max(tex.a, 0.0001);
    // The glass frost is the blurred wallpaper mixed toward the base tint
    // (glass.frag's uDetail/tint formula). Only frosted glass surfaces use it.
    vec3 glassFrost = mix(frostAmb, base, 0.28);
    ink = mix(ink, glassFrost, frost * 0.8);
    // Specular from the tile's coverage, so the light can follow the pointer.
    vec2 tx = texel;
    float hl = texture(source, fract(uv - vec2(tx.x, 0.0))).a;
    float hr = texture(source, fract(uv + vec2(tx.x, 0.0))).a;
    float hu = texture(source, fract(uv - vec2(0.0, tx.y))).a;
    float hd = texture(source, fract(uv + vec2(0.0, tx.y))).a;
    vec3 nrm = normalize(vec3((hl - hr) * 4.0, (hu - hd) * 4.0, 1.0));
    // The specular uses the opposite of the rim's pointer light.
    vec3 specLight = normalize(vec3(-lightDir.x, -lightDir.y, lightDir.z));
    float spec = pow(max(dot(nrm, specLight), 0.0), 12.0);
    spec *= smoothstep(0.02, 0.4, tex.a) * specStrength;
    // Soft light preserves the surface luminance, plain ink keeps the pattern
    // weight.  Mix between the two so lowering softMix reduces only the
    // shading, not the pattern's opacity.
    vec3 soft = softLight(gres, ink);
    vec3 pres = clamp(mix(ink, soft, softMix) + vec3(spec), 0.0, 1.0);

    // Composite pattern over grade over base, then express the result as a
    // single layer over the base that is already on screen.
    float aOut = a + ga * (1.0 - a);
    vec3 d = pres * a + gres * ga * (1.0 - a) + base * (1.0 - a) * (1.0 - ga);
    vec3 cOut = (d - base * (1.0 - aOut)) / max(aOut, 0.0001);
    fragColor = withRim(cOut, aOut, aR, rimTint);
}
