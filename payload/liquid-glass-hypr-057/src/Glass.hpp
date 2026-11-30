#pragma once

// Per-layer-surface glass state.
//
// Every frame the surface renders, Glass::render() draws liquid glass behind
// each pill listed in the surface's geometry file, straight into the current
// framebuffer, before the layer content itself draws. Pixels never leave the
// GPU: region blit -> half-res blur pyramid -> glass quad. After this returns,
// the original renderLayer draws text/icons crisply on top.
//
// A surface with no (or unreadable) geometry file is skipped silently: glass
// simply doesn't draw there. That is also the no-plugin-misconfig fallback.

#include "RimFollow.hpp"
#include <hyprland/src/desktop/view/LayerSurface.hpp>
#include <hyprland/src/render/Context.hpp>
#include <hyprland/src/render/Framebuffer.hpp>
#include <hyprland/src/render/Shader.hpp>

namespace Render {
    class CRenderContext;
}

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <map>
#include <optional>
#include <cstdint>
#include <string>
#include <vector>

struct SPill {
    // Framebuffer-absolute px (converted at parse with the measured ratio).
    // projectBoxToTarget takes these directly (monitor-local fb px, same
    // convention as upstream MONITORBOX).
    float x = 0, y = 0, w = 0, h = 0;
    float r[4] = {0, 0, 0, 0}; // tl, tr, br, bl, framebuffer px
    float fl[2] = {0, 0}; // notch flare shoulders (left, right), fb px
    // Per-pill squircle smoothing override 0..1; -1 = follow the global
    // plugin:liquidglass:squircle_f. Lets animation geometry opt out: the
    // pibble launch reveal publishes its growing circle with sq: 0 so it
    // stays a true circle while everything else goes squircle.
    float sq = -1;
    // Optional liquid union: x/y/w/h is the union bbox; ua/ub are two
    // sub-shapes relative to that bbox (fb px), uk is the smooth-min neck.
    bool unionOn = false;
    float ua[4] = {0, 0, 0, 0};
    float uar[4] = {0, 0, 0, 0};
    float ub[4] = {0, 0, 0, 0};
    float ubr[4] = {0, 0, 0, 0};
    float uk = 0;
};

namespace lg {

// Damage only the edge bands where a cursor-following rim can change. The
// rim is exp-decayed and confined to `pad` px inside the silhouette; damaging
// the whole surface on every filter step made a 4K window repaint 8.3 Mpx per
// frame for ~2 s after each pointer move. Four strips are exactly equivalent
// and scale with perimeter, not area.
void damageEdgeBands(PHLMONITOR monitor, const CBox& fbBox, double padFb);

// True when a main-pass window box on this monitor intersects `fbRegion`
// (monitor-local fb px). Layer glass uses it to refuse a cached backdrop when
// a window below the layer could have changed underneath the pill.
bool windowOverlapsRegion(MONITORID mon, const CBox& fbRegion);

// Hash of the geometry of every main-pass window box intersecting `fbRegion`.
// A pill capture is valid across frames only while this hash is unchanged; a
// window move/resize changes the backdrop under the pill even when the damage
// itself is small. Content-only changes in a stationary window still reuse the
// capture (bounded separately by the damage-area threshold in Glass.cpp).
uint64_t windowRegionKey(MONITORID mon, const CBox& fbRegion);

// Per-pill capture cache: identical blurred backdrop reused across frames
// whose damage is confined to the pill's own content (typing, progress bars,
// clocks). The capture itself must be full-pill (see damageCovers), so one
// full capture primes the cache; subsequent content-only frames reuse it and
// skip the blit + Kawase + bokeh entirely.
struct SPillCapture {
    SP<Render::IFramebuffer> a, b, c, t;
    bool valid = false;
    int  rx0 = 0, ry0 = 0, rw = 0, rh = 0; // capture region (fb px)
    int  px0 = 0, py0 = 0, px1 = 0, py1 = 0; // pill pixel rect
    float bx = 0, by = 0, bw = 0, bh = 0;    // true fractional pill rect
    float r0 = 0, r1 = 0, r2 = 0, r3 = 0;    // corner radii
    float fl0 = 0, fl1 = 0, sq = -1;          // flare + smoothing
    bool unionOn = false;
    int  hw = 0, hh = 0, capDiv = 0, passes = 0;
    bool bokehOn = false;
    float bokeh = 0, effR = 0;
    uint64_t tuneGen = 0;
    int  srcW = 0, srcH = 0;
    // Geometry hash of the overlapping main-pass windows when this capture
    // was taken. A move/resize invalidates the cache; a stationary window
    // with content-only damage does not.
    uint64_t winKey = 0;
};

// Pick the working-resolution divisor from the blur the user actually asked
// for. The capture is downsampled by this divisor before the glass shader
// samples it; a working texel larger than ~2x the realized blur radius would
// become the dominant blur (and alias high-frequency backdrops). Measured
// against capture_scale=1 + the full chain: PSNR 62-69 dB on smooth backdrops
// at 2R, max 1/255. Capped at 2: a 4:1 GL_LINEAR glBlit is not a proper box
// filter (it skips source texels) and aliases detail; 2:1 is an exact box.
// The user's capture_scale remains an upper bound (lower = sharper).
inline int effectiveCapDiv(float userRadius, int userPasses, float monitorScale, int userCapDiv) {
    const float r = std::max(0.0f, userRadius);
    const int   p = std::max(1, userPasses);
    const float s = std::max(monitorScale, 0.01f);
    // Screen-space blur radius realized by the Kawase chain (fb px):
    //   R = radius * sqrt(iters) * monitorScale.
    const float R = r * std::sqrt((float)p) * s;
    int         div = (int)std::floor(2.0f * R);
    div = std::clamp(div, 1, 2);
    return std::clamp(div, 1, std::max(1, userCapDiv));
}

} // namespace lg

struct SGlassUniforms {
    GLint proj = -1;
    GLint pad = -1; // pill subrect inside the (shadow-expanded) draw quad
    GLint blur = -1;
    GLint sharp = -1;   // over-rim sharp capture (unit 1)
    GLint rimBlur = -1; // 0 regular, 1 over-rim sharp->r3 ramp
    GLint capOrigin = -1, capScale = -1;
    GLint texel = -1; // 1 / uBlur size
    GLint baseColor = -1;
    GLint power = -1, shape = -1;
    GLint a = -1, b = -1, c = -1, d = -1, fpower = -1;
    GLint noise = -1;
    GLint glowW = -1, glowB = -1, glowE0 = -1, glowE1 = -1, glowT = -1;
    GLint usePill = -1, radii = -1, flare = -1, box = -1, opacity = -1;
    GLint fade = -1;    // window open/close fade 0..1 (uFade, LG_WINDOW only)
    GLint squircleF = -1; // shared corner smoothing 0..1 (uSquircleF)
    GLint shadowColor = -1, shadowA = -1, shadowOff = -1, shadowBlur = -1;
    GLint ca = -1;
    GLint detail = -1; // detail preservation 0..1
    GLint lensBand = -1; // 0 full-field lens (pills), 1 band-confined (windows)
    GLint overRim = -1; // 0 glass under content, 1 rim-only overdraw
    GLint bevW = -1;    // precomputed bevel band (saves per-fragment log)
    GLint edgePx = -1;  // precomputed trio width (saves per-fragment log)
    GLint logCME = -1;  // precomputed log(uC*M_E) for f_func exp fast path
    GLint unionOn = -1, unionA = -1, unionAR = -1, unionB = -1, unionBR = -1, unionK = -1;
    GLint maskOn = -1, maskCenter = -1, maskRadius = -1;
    GLint rimLight = -1, rimStrength = -1, rimWidth = -1, rimAngle = -1, rimSplay = -1, rimShade = -1;
    // Relief carved into the glass surface (glass.frag). Shared by the
    // window shader (LG_WINDOW) and the layer shader (LG_LAYER_MESH).
    GLint glassMesh = -1, meshBand = -1, meshPeriod = -1, meshWidth = -1, meshDepth = -1, meshRefract = -1;
    GLint meshHoles = -1, meshView = -1, meshAngle = -1, meshExtrude = -1, meshShear = -1, meshPattern = -1, meshGap = -1, meshBevel = -1;
    GLint patternIntensity = -1;
    GLint surfPatternOn = -1, surfPatternCell = -1, surfPatternAspect = -1, surfPatternDepth = -1, surfPatternFrost = -1, surfPatternOpacity = -1, surfPatternRefract = -1, surfPatternScatter = -1;
    GLint patternTex = -1, patternOn = -1, patternCell = -1, patternAspect = -1, patternThick = -1, patternSoft = -1;
};

struct SKawaseU {
    GLint tex = -1, radius = -1, halfpixel = -1;
    GLint proj = -1;
};

struct SBokehU {
    GLint tex = -1, radius = -1, halfpixel = -1, bokeh = -1;
    GLint proj = -1;
};

struct SLayerRingU {
    GLint proj = -1, blur = -1, inner = -1, quad = -1, thick = -1, round = -1;
    GLint tint = -1, tint2 = -1, lerp = -1, tintMix = -1, a = -1;
    GLint throwMax = -1, winSize = -1, winR = -1, shape = -1;
    GLint lA = -1, lB = -1, lC = -1, lD = -1, lFPower = -1;
    GLint logCME = -1;
    GLint glowW = -1, glowE0 = -1, glowE1 = -1, glowT = -1, glowBias = -1;
    GLint radii = -1, useRadii = -1, winRadii = -1, fadeTop = -1, fadeMid = -1, fadeBottom = -1, fadeAng = -1;
    GLint shCol = -1, shA = -1, shOff = -1, shBlur = -1;
    GLint flare = -1, push = -1, squircleF = -1;
    // Apple rim light (same ring.frag branch as window borders). Layer
    // borders defaulted to the legacy bevel before rim-only widgets needed it.
    GLint rimLight = -1, rimStrength = -1, rimWidth = -1, rimAngle = -1, rimSplay = -1, rimShade = -1;
    GLint rimAtInner = -1, rimShift = -1;
    GLint rimSampleShift = -1;
    GLint rimOverlay = -1;
};

class CGlassLayer {
  public:
    explicit CGlassLayer(PHLLS surface);
    ~CGlassLayer() = default;

    [[nodiscard]] PHLLS get() const { return m_surface.lock(); }

    void render(Render::CRenderContext& ctx, PHLMONITOR monitor);

    // Rim-only mode (master switch off): capture the backdrop before the
    // layer content, then draw just the Apple rim on top of it after. The
    // capture and the draw are separate pass elements so the rim is not
    // buried under the QML fallback background.
    void captureRim(Render::CRenderContext& ctx, PHLMONITOR monitor);
    void drawRim(Render::CRenderContext& ctx, PHLMONITOR monitor);

    // Union of last frame's pills in monitor-local LOGICAL px (for the pass
    // element's boundingBox). Lags one frame behind morphs; padded for the
    // shadow halo. Survives empty-geometry frames (file deleted) so the pass
    // keeps culling against the last known union instead of fullscreen.
    // Nullopt until the first successful render.
    [[nodiscard]] std::optional<CBox> glassBounds() const {
        if (m_boundsLog.w <= 0 || m_boundsLog.h <= 0)
            return std::nullopt;
        return m_boundsLog;
    }

    // Damage only the edge bands (pointer motion, cursor-follow rim).
    void damageRim();

    // Cursor ghost guard: when the pointer is inside (or its shadow overlaps)
    // the glass, repaint the whole capture region so the next blit cannot
    // reuse stale cursor pixels from the work buffer.
    void damageBodyIfNear(const Vector2D& global, double pad);

  private:
    static constexpr int PAD_PX = 32; // refraction bleed around each pill

    // Geometry contract (qml/GlassLayout.qml):
    //   ~/.cache/liquid-glass-hypr/liquidglass-<name>-<MON>.json, one file
    //   per publisher:
    //   {"monitor":"DP-1","ns":"quickshell","surface":{"w":2560,"h":780},
    //    "pills":[{x,y,w,h,"r":[tl,tr,br,bl]}, ...]}
    // Logical px, surface-relative. A file applies to this surface when its
    // surface size matches (ratio tolerance below) AND, when the file names
    // one, its "ns" equals the layer namespace. The namespace check keeps
    // near-identical surfaces apart (e.g. a 1368x896 bar and a 1368x900
    // launcher are within 1% of each other, so size alone draws the bar's
    // pills on the launcher at ITS origin — the screen edge). Files without
    // "ns" keep the legacy size-only routing.
    [[nodiscard]] bool loadGeometry(PHLMONITOR monitor, const CBox& surfBox, const std::string& ns, std::vector<SPill>& pills,
                                    bool forBorders = false);
    void ensureShaders();
    void ensureRing();
    void ensureKawase(int hw, int hh, unsigned int format);
    void ensureChain(int hw, int hh, unsigned int format); // lazy: only when passes>0
    void ensureBokeh(int hw, int hh, unsigned int format); // lazy: only when bokeh on
    void ensurePillCap(lg::SPillCapture& cap, int hw, int hh, int passes, bool bokeh, unsigned int format);
    void bokehPassTo(const SP<Render::IFramebuffer>& src, const SP<Render::IFramebuffer>& dst, float radius, float strength);
    void kawaseDown(const SP<Render::IFramebuffer>& src, const SP<Render::IFramebuffer>& dst, float radius);
    void kawaseUp(const SP<Render::IFramebuffer>& src, const SP<Render::IFramebuffer>& dst, float radius);
    void bokehPass(float radius, float strength);
    void blitRegion(SP<Render::IFramebuffer> src, int sx0, int sy0, int sx1, int sy1);
    void blurPyramid(float radius, int passes);
    void drawPill(Render::CRenderContext& ctx, const SPill& pill, const Vector2D& capSize);

    PHLLSREF m_surface;

    SP<Render::IFramebuffer> m_halfA; // L0: capture at half res (uBlur source)
    SP<Render::IFramebuffer> m_halfB; // L1: quarter res
    SP<Render::IFramebuffer> m_halfC; // L2: eighth res
    SP<Render::IFramebuffer> m_halfT; // bokeh output (L0 size)

    SP<CShader> m_glass;
    SP<CShader> m_kawDown;
    SP<CShader> m_kawUp;
    SP<CShader> m_bokeh;
    SP<CShader> m_ring;
    SGlassUniforms m_gu;
    SKawaseU m_kd;
    SKawaseU m_ku;
    SBokehU m_bo;
    SLayerRingU m_ru;
    bool m_shadersOk = false;
    bool m_ringOk = false;

    // Own fullscreen unit quad ([0,1] pos + uv). Never touch Hyprland's
    // internal VAOs: explicit ownership, zero coupling. Leaked with the rest
    // on unload (see main.cpp) — deleting GL objects off-context SEGVs.
    GLuint m_vao = 0;
    GLuint m_vbo = 0;

    // Last rendered pill union (logical, padded). See glassBounds().
    CBox m_boundsLog{0, 0, 0, 0};
    bool m_boundsOk = false;
    Vector2D m_lastMonPos{0, 0};
    // Rim-only frame handoff: captureRim() fills these in the pre pass,
    // drawRim() consumes them after the layer content. m_rimCapBox is the
    // framebuffer-px capture region; m_halfA holds its quarter-res copy.
    std::vector<SPill> m_rimPills;
    CBox m_rimCapBox{0, 0, 0, 0};
    bool m_rimReady = false;
    // One smoothed cursor-follow state per pill (the bar's pills reorder only
    // on layout changes; a state follows its slot).
    std::vector<lg::SRimFollowState> m_rimFollow;
    // Per-pill blurred-backdrop cache (content-only frames skip the capture,
    // Kawase chain and bokeh). Indexed by pill slot.
    std::vector<lg::SPillCapture> m_pillCap;
    // Cached geometry state: if the shared scan generation, the surface box
    // and the tune generation are unchanged, the pills from last frame are
    // still exact. Lets render() skip loadGeometry entirely on frames whose
    // damage misses the glass bounds.
    uint64_t m_geoGen = 0;
    CBox m_lastSurfBox{0, 0, 0, 0};
    bool m_haveSurfBox = false;
    // Tune generation at last damage: prefs/matugen edits repaint via
    // damage-on-change instead of a damage-every-frame loop.
    uint64_t m_tuneGen = 0;

    // One geometry file per publisher (dock, bar, ...). Files are matched to
    // THIS surface by the surface's logical size, which QML reports exactly
    // and which is distinctive per widget surface. Parsed only on change.
    struct SGeoFile {
        std::filesystem::file_time_type stamp = std::filesystem::file_time_type::min();
        std::vector<SPill> pills; // framebuffer px (surface origin + ratio)
        bool parsed = false;
        // Valid file, but its "ns" names another layer surface. Cached so the
        // decision isn't re-parsed every frame; also drops any pills cached
        // from a pre-"ns" version of the same file.
        bool foreign = false;
        // The publisher asked for full-surface glass: x/y/w/h come from the
        // live layer-surface box (computed every frame below), not from the
        // cached parse. Only radius/squircle are kept from the file, so a
        // surface resize is reflected on the very same frame instead of
        // waiting for the next geometry write (and never freezes if no write
        // lands at all).
        bool full = false;
        // Last good surfaceBox/declaredSize ratio. A layer surface commits its
        // new size a frame or two after QML has already laid out and published
        // the new pill geometry (and vice versa on shrink), which makes the
        // live ratio briefly insane. For a namespace-matched publisher the
        // previous ratio is still correct, so reuse it instead of dropping the
        // file for those frames (that was the launcher's transparent mid-resize
        // band). 0 = no successful parse yet.
        double ratioX = 0, ratioY = 0;
        // Optional circular clip published with the pills (launcher iris open).
        // Framebuffer px, offset from the surface origin; radius in fb px.
        bool hasMask = false;
        double maskX = 0, maskY = 0, maskR = 0;
    };
    std::map<std::string, SGeoFile> m_geoFiles;

    // Active circular clip for this surface's glass (see SGeoFile::hasMask).
    struct SMaskCircle {
        bool   on = false;
        double cx = 0, cy = 0, r = 0;
    };
    SMaskCircle m_mask;
};
