#include "PatternTile.hpp"

#include <GLES3/gl32.h>
#include <hyprland/src/render/Renderer.hpp>

#include <png.h>

#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace lg {

namespace {

struct SState {
    SP<Render::ITexture>             tex;
    bool                             enabled = false;
    float                            scale   = 58.0f;
    float                            aspect  = 1.0f;
    std::string                      path;
    std::filesystem::file_time_type  jsonStamp{};
    std::filesystem::file_time_type  tileStamp{};
    std::chrono::steady_clock::time_point lastCheck{};
};

SState& state() {
    static SState s;
    return s;
}

std::string readFile(const std::string& path) {
    std::ifstream in(path);
    if (!in)
        return {};
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

std::string jsonString(const std::string& s, const char* key) {
    const std::string k = std::string("\"") + key + "\"";
    auto              p = s.find(k);
    if (p == std::string::npos)
        return {};
    p = s.find(':', p + k.size());
    if (p == std::string::npos)
        return {};
    p = s.find('"', p + 1);
    if (p == std::string::npos)
        return {};
    const auto q = s.find('"', p + 1);
    if (q == std::string::npos)
        return {};
    return s.substr(p + 1, q - p - 1);
}

float jsonNumber(const std::string& s, const char* key, float fallback) {
    const std::string k = std::string("\"") + key + "\"";
    auto              p = s.find(k);
    if (p == std::string::npos)
        return fallback;
    p = s.find(':', p + k.size());
    if (p == std::string::npos)
        return fallback;
    const char* begin = s.c_str() + p + 1;
    char*       end   = nullptr;
    const float v     = std::strtof(begin, &end);
    return end != begin && std::isfinite(v) ? v : fallback;
}

bool jsonBool(const std::string& s, const char* key, bool fallback) {
    const std::string k = std::string("\"") + key + "\"";
    auto              p = s.find(k);
    if (p == std::string::npos)
        return fallback;
    p = s.find(':', p + k.size());
    if (p == std::string::npos)
        return fallback;
    p = s.find_first_not_of(" \t\r\n", p + 1);
    if (p == std::string::npos)
        return fallback;
    if (s.compare(p, 4, "true") == 0)
        return true;
    if (s.compare(p, 5, "false") == 0)
        return false;
    return fallback;
}

SP<Render::ITexture> loadTile(const std::string& path) {
    png_image image{};
    image.version = PNG_IMAGE_VERSION;
    if (!png_image_begin_read_from_file(&image, path.c_str()))
        return nullptr;

    image.format = PNG_FORMAT_BGRA;
    std::vector<png_byte> pixels(PNG_IMAGE_SIZE(image));
    if (!png_image_finish_read(&image, nullptr, pixels.data(), 0, nullptr)) {
        png_image_free(&image);
        return nullptr;
    }

    auto tex = g_pHyprRenderer->createTexture((int)image.width, (int)image.height, pixels.data());
    png_image_free(&image);
    if (!tex)
        return nullptr;

    tex->setTexParameter(GL_TEXTURE_WRAP_S, GL_REPEAT);
    tex->setTexParameter(GL_TEXTURE_WRAP_T, GL_REPEAT);
    tex->setTexParameter(GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    // Mipmaps keep the 512px tile from shimmering when it is compressed into
    // a thin border band. ES3 handles NPOT mipmaps.
    if (tex->m_texID) {
        glBindTexture(GL_TEXTURE_2D, tex->m_texID);
        glGenerateMipmap(GL_TEXTURE_2D);
        tex->setTexParameter(GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR);
    } else {
        tex->setTexParameter(GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    }
    return tex;
}

} // namespace

const SPatternTile& patternTile() {
    SState&            s = state();
    static SPatternTile out;

    const auto now = std::chrono::steady_clock::now();
    if (s.lastCheck.time_since_epoch().count() != 0 && now - s.lastCheck < std::chrono::milliseconds(200)) {
        out.tex     = s.tex;
        out.enabled = s.enabled && s.tex != nullptr;
        out.scale   = s.scale;
        out.aspect  = s.aspect;
        out.path    = s.path;
        return out;
    }
    s.lastCheck = now;

    const char* home = std::getenv("HOME");
    if (!home || !*home) {
        out = SPatternTile{};
        return out;
    }

    const std::string jsonPath = std::string(home) + "/.cache/quickshell/pattern.json";
    std::error_code   ec;
    const auto        js = std::filesystem::last_write_time(jsonPath, ec);
    if (ec) {
        s.enabled = false;
        s.tex.reset();
    } else if (js != s.jsonStamp || s.path.empty()) {
        s.jsonStamp = js;
        const auto json = readFile(jsonPath);
        s.enabled       = jsonBool(json, "enabled", false);
        s.scale         = std::max(1.0f, jsonNumber(json, "scale", 58.0f));
        s.aspect        = std::max(0.05f, jsonNumber(json, "aspect", 1.0f));
        std::string tile = jsonString(json, "tile");
        if (tile.rfind("file://", 0) == 0)
            tile = tile.substr(7);
        s.path = tile;
        if (!s.enabled || s.path.empty())
            s.tex.reset();
    }

    if (s.enabled && !s.path.empty()) {
        const auto ts = std::filesystem::last_write_time(s.path, ec);
        if (ec) {
            s.enabled = false;
            s.tex.reset();
        } else if (ts != s.tileStamp || !s.tex) {
            s.tileStamp = ts;
            if (auto tex = loadTile(s.path))
                s.tex = tex;
            else
                s.enabled = false;
        }
    }

    out.tex     = s.tex;
    out.enabled = s.enabled && s.tex != nullptr;
    out.scale   = s.scale;
    out.aspect  = s.aspect;
    out.path    = s.path;
    return out;
}

} // namespace lg
