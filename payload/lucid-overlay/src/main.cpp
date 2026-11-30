// lucid-overlay: standalone soft-light backdrop blend for the wallpaper
// overlay layer. Kept separate from liquid-glass-hypr by design.

#include "BlendPass.hpp"

#include <hyprland/src/desktop/view/LayerSurface.hpp>
#include <hyprland/src/helpers/time/Time.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/render/Context.hpp>
#include <hyprland/src/render/Renderer.hpp>

#include <memory>

HANDLE         PHANDLE = nullptr;
CFunctionHook* G_HOOK  = nullptr;

using RenderLayerFn = void (*)(
    Render::IHyprRenderer*, Render::CRenderContext&, PHLLS, PHLMONITOR, const Time::steady_tp&, bool, bool, bool);
RenderLayerFn G_ORIG = nullptr;

void hkRenderLayer(
    Render::IHyprRenderer* self, Render::CRenderContext& ctx, PHLLS surface, PHLMONITOR monitor,
    const Time::steady_tp& now, bool popups, bool lockscreen, bool workspaceScene) {
    if (ctx.m_renderingSnapshot) {
        G_ORIG(self, ctx, surface, monitor, now, popups, lockscreen, workspaceScene);
        return;
    }

    if (!popups && surface && surface->mapped() && surface->m_namespace == "lucid-overlay" && lg::blendReady()) {
        const auto tex = surface->wlSurface() ? surface->wlSurface()->resource()->m_current.texture : nullptr;
        if (tex) {
            const float fade = surface->alpha()[Desktop::View::LS_ALPHA_FADE]->value();
            ctx.m_pass.add(makeUnique<CBlendPassElement>(CBlendPassElement::SData{tex, fade}));
            return;
        }
    }

    G_ORIG(self, ctx, surface, monitor, now, popups, lockscreen, workspaceScene);
}

APICALL EXPORT std::string PLUGIN_API_VERSION() {
    return HYPRLAND_API_VERSION;
}

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    PHANDLE = handle;

    for (const auto& match: HyprlandAPI::findFunctionsByName(PHANDLE, "renderLayer")) {
        if (!(match.demangled.contains("renderLayer") && match.demangled.contains("LayerSurface")))
            continue;
        G_HOOK = HyprlandAPI::createFunctionHook(PHANDLE, match.address, (void*)hkRenderLayer);
        if (G_HOOK && G_HOOK->hook()) {
            G_ORIG = reinterpret_cast<RenderLayerFn>(G_HOOK->m_original);
            break;
        }
        G_HOOK = nullptr;
    }

    if (!G_ORIG)
        HyprlandAPI::addNotification(PHANDLE, "[lucid-overlay] renderLayer hook failed", CHyprColor{1, 0.2, 0.2, 1}, 5000);

    return {"lucid-overlay", "Soft-light blend for the wallpaper overlay", "Lucid", "0.1.0"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    if (G_HOOK) {
        HyprlandAPI::removeFunctionHook(PHANDLE, G_HOOK);
        G_HOOK = nullptr;
    }
}
