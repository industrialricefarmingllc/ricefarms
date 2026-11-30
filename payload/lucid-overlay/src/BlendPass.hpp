#pragma once

// Real backdrop soft-light blend for the Lucid wallpaper overlay layer.
// This is deliberately a separate plugin from liquid-glass-hypr.

#include <hyprland/src/render/Framebuffer.hpp>
#include <hyprland/src/render/Shader.hpp>
#include <hyprland/src/render/pass/PassElement.hpp>

#include <optional>
#include <vector>

namespace lg {
bool blendReady();
void renderBlend(Render::CRenderContext& ctx, const SP<Render::ITexture>& source, float alpha);
} // namespace lg

class CBlendPassElement : public IPassElement {
  public:
    struct SData {
        SP<Render::ITexture> source;
        float                alpha = 1.F;
    };

    explicit CBlendPassElement(const SData& data);

    std::vector<UP<IPassElement>> draw(Render::CRenderContext& ctx) override;
    [[nodiscard]] bool            needsLiveBlur(Render::CRenderContext& ctx) override { return false; }
    [[nodiscard]] bool            needsPrecomputeBlur(Render::CRenderContext& ctx) override { return false; }
    [[nodiscard]] std::optional<CBox> boundingBox(Render::CRenderContext& ctx) override;
    [[nodiscard]] bool            disableSimplification(Render::CRenderContext& ctx) override { return false; }

    [[nodiscard]] const char* passName() override { return "CBlendPassElement"; }
    [[nodiscard]] ePassElementType type() override { return EK_CUSTOM; }

  private:
    SData m_data;
};
