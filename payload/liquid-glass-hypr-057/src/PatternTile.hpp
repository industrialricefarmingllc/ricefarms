#pragma once

// Live bridge to Lucid's surface-pattern pipeline.
//
// The shell already rasterizes the active SVG pattern into a seamless RGBA
// tile and publishes it in ~/.cache/quickshell/pattern.json. This module
// loads that tile on demand, watches the JSON/tile stamps, and exposes the
// texture + native pattern scale to the glass shader. No SVG parser, and no
// shader rebuild when the pattern changes.

#include <hyprland/src/render/Texture.hpp>

#include <string>

namespace lg {

struct SPatternTile {
    SP<Render::ITexture> tex;
    bool                 enabled = false;
    float                scale   = 58.0f; // native tile width, logical px
    float                aspect  = 1.0f;  // tile width / height
    std::string          path;
};

// Loads/reloads the active tile if its JSON or PNG changed. Must be called
// from the render thread (it creates/updates a GL texture).
const SPatternTile& patternTile();

} // namespace lg
