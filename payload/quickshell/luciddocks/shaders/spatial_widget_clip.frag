#version 440
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(binding = 1) uniform sampler2D source;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 viewport;
    vec4 rect;
    vec4 inner;  // card rect in quad-local px (the quad is grown by the pad)
    float hover; // 1 = card hidden behind the subject, 0 = card fully forward
} u;
void main() {
    vec2 local = qt_TexCoord0 * u.rect.zw;
    vec2 uv = (u.rect.xy + local) / u.viewport;
    vec4 c = texture(source, uv);
    // On hover the whole quad fades, pad included: the card's glass shadow
    // belongs to the card that came forward, and keeping the pad painted over
    // it made a rectangle of wallpaper sit on top of the lifted card. Neighbour
    // quads that overlap it are dropped in QML (see underHoveredCard).
    fragColor = c * u.qt_Opacity * u.hover;
}
