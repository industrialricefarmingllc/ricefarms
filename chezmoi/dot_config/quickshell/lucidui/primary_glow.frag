// Rim light + radial overlay for primary-coloured backgrounds.
//
// The rim is the same two-pole, top-left/bottom-right treatment used by the SVG
// pattern surfaces. The radial gradient is composited with an overlay blend,
// so it lifts the centre without turning the fill into a flat white wash.
//
// Source of truth is this .frag; the .qsb beside it is build output:
//   /usr/lib/qt6/bin/qsb --qt6 primary_glow.frag -o primary_glow.frag.qsb

#version 440
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 baseColor;
    vec4 rimColor;
    vec4 glowColor;
    vec2 itemSize;
    vec4 radii;
    float exponent;
    float rimStrength;
    float glowStrength;
    vec2 glowCenter;
    float glowRadius;
};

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

vec3 overlayBlend(vec3 base, vec3 blend) {
    return mix(2.0 * base * blend,
               1.0 - 2.0 * (1.0 - base) * (1.0 - blend),
               step(vec3(0.5), base));
}

void main() {
    vec3 base = baseColor.rgb;
    vec2 p = (qt_TexCoord0 - vec2(0.5)) * itemSize;
    vec2 halfBox = itemSize * 0.5;
    float sd = sdSquircleBox4(p, halfBox, radii, exponent);
    float fw = clamp(fwidth(sd) * 0.6, 0.35, 1.4);
    float bodyA = 1.0 - smoothstep(-fw, fw, sd);
    if (bodyA <= 0.001) {
        fragColor = vec4(0.0);
        return;
    }

    float cr = max(8.0, cornerRadius(p, radii));
    float inner = -sd;
    float r0 = 0.02 * cr;
    float r1 = 0.06 * cr;
    float rim = smoothstep(r0 - fw, r0 + fw, inner) * (1.0 - smoothstep(r1 - fw, r1 + fw, inner));
    float e = clamp(fwidth(sd), 0.5, 1.5);
    float gx = sdSquircleBox4(p + vec2(e, 0.0), halfBox, radii, exponent) - sdSquircleBox4(p - vec2(e, 0.0), halfBox, radii, exponent);
    float gy = sdSquircleBox4(p + vec2(0.0, e), halfBox, radii, exponent) - sdSquircleBox4(p - vec2(0.0, e), halfBox, radii, exponent);
    vec2 en = normalize(vec2(gx, gy) + vec2(0.00001));
    float rimAngle = -0.7853981634;
    float graw = abs(sin(atan(en.y, en.x) - rimAngle));
    float gcap = clamp((graw - 0.5) / 0.5, 0.0, 1.0);
    gcap = gcap * gcap * (3.0 - 2.0 * gcap);
    float aR = clamp(rim * rimStrength * gcap, 0.0, 1.0);

    vec2 c = (glowCenter - vec2(0.5)) * itemSize;
    float rr = length(p - c) / max(1.0, glowRadius * min(itemSize.x, itemSize.y));
    float aG = glowStrength * (1.0 - smoothstep(0.0, 1.0, rr));
    vec3 glow = overlayBlend(base, glowColor.rgb);

    vec3 desired = mix(mix(base, glow, aG), rimColor.rgb, aR);
    float aOut = (1.0 - (1.0 - aG) * (1.0 - aR)) * bodyA;
    vec3 cOut = (desired - base * (1.0 - aOut)) / max(aOut, 0.0001);
    fragColor = vec4(cOut * aOut, aOut);
}
