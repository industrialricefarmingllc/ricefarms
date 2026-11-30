// lucid-wash: Hyprland 0.57 wallpaper wash for windows and shell layers.
//
// Draws the 10% blurred-wallpaper texture after window content and after
// layer content. Window geometry is live; layer pill geometry comes from
// Quickshell's existing GlassLayout bridge.

#include "WindowWash.hpp"

#include <hyprland/src/helpers/time/Time.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/render/Renderer.hpp>

#include <memory>
#include <fstream>

HANDLE         PHANDLE       = nullptr;
CFunctionHook* G_HOOK        = nullptr;
CFunctionHook* G_LAYER_HOOK  = nullptr;

using RenderWindowFn = void (*)(
    Render::IHyprRenderer*, Render::CRenderContext&, PHLWINDOW, PHLMONITOR, const Render::SWindowRenderPresentation&,
    const Time::steady_tp&, bool, Render::eRenderPassMode, bool, bool);

RenderWindowFn G_ORIG = nullptr;

using RenderLayerFn = void (*)(
    Render::IHyprRenderer*, Render::CRenderContext&, PHLLS, PHLMONITOR, const Time::steady_tp&, bool, bool, bool);

RenderLayerFn G_LAYER_ORIG = nullptr;

void hkRenderWindow(
    Render::IHyprRenderer* self, Render::CRenderContext& ctx, PHLWINDOW window, PHLMONITOR monitor,
    const Render::SWindowRenderPresentation& presentation, const Time::steady_tp& now, bool decorate,
    Render::eRenderPassMode passMode, bool ignorePosition, bool standalone) {
    G_ORIG(self, ctx, window, monitor, presentation, now, decorate, passMode, ignorePosition, standalone);

    {
        static int n = 0;
        if (n++ < 5)
            std::ofstream("/tmp/lucid-wash.log", std::ios::app)
                << "hook mode=" << (int)passMode << " win=" << (window ? "yes" : "no")
                << " mapped=" << (window ? window->mapped() : false)
                << " hidden=" << (window ? window->isHidden() : true) << "\n";
    }

    if (ctx.m_renderingSnapshot)
        return;
    if (passMode != Render::RENDER_PASS_ALL && passMode != Render::RENDER_PASS_MAIN)
        return;
    if (!window || !window->mapped() || window->isHidden())
        return;

    if (auto wash = lg::washTexture()) {
        if (auto draw = lg::windowWashSnapshot(window, monitor, presentation)) {
            {
                static int n = 0;
                if (n++ < 20) {
                    std::ofstream("/tmp/lucid-wash.log", std::ios::app)
                        << "add class=" << window->metadata().appID() << " box=" << draw->box.x << "," << draw->box.y
                        << " " << draw->box.w << "x" << draw->box.h << " alpha=" << draw->alpha
                        << " rad=" << draw->radii[0] << " mode=" << (int)passMode << "\n";
                }
            }
            ctx.m_pass.add(makeUnique<CWindowWashPassElement>(CWindowWashPassElement::SData{*draw, wash}));
        }
    }
}


void hkRenderLayer(
    Render::IHyprRenderer* self, Render::CRenderContext& ctx, PHLLS surface, PHLMONITOR monitor,
    const Time::steady_tp& now, bool popups, bool lockscreen, bool workspaceScene) {
    G_LAYER_ORIG(self, ctx, surface, monitor, now, popups, lockscreen, workspaceScene);

    if (ctx.m_renderingSnapshot || popups || lockscreen || !surface || !surface->mapped())
        return;
    if (auto wash = lg::washTexture()) {
        for (const auto& draw : lg::layerWashSnapshots(surface, monitor)) {
            {
                static int n = 0;
                if (n++ < 20)
                    std::ofstream("/tmp/lucid-wash.log", std::ios::app)
                        << "add layer ns=" << surface->m_namespace << " box=" << draw.box.x << "," << draw.box.y
                        << " " << draw.box.w << "x" << draw.box.h << " alpha=" << draw.alpha << "\n";
            }
            ctx.m_pass.add(makeUnique<CWindowWashPassElement>(CWindowWashPassElement::SData{draw, wash}));
        }
    }
}

APICALL EXPORT std::string PLUGIN_API_VERSION() {
    return HYPRLAND_API_VERSION;
}

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    PHANDLE = handle;

    for (const auto& match: HyprlandAPI::findFunctionsByName(PHANDLE, "renderWindow")) {
        if (!(match.demangled.contains("renderWindow") && match.demangled.contains("IHyprRenderer")))
            continue;
        G_HOOK = HyprlandAPI::createFunctionHook(PHANDLE, match.address, (void*)hkRenderWindow);
        if (G_HOOK && G_HOOK->hook()) {
            G_ORIG = reinterpret_cast<RenderWindowFn>(G_HOOK->m_original);
            break;
        }
        G_HOOK = nullptr;
    }

    if (!G_ORIG)
        HyprlandAPI::addNotification(PHANDLE, "[lucid-wash] renderWindow hook failed", CHyprColor{1, 0.2, 0.2, 1}, 5000);

    for (const auto& match: HyprlandAPI::findFunctionsByName(PHANDLE, "renderLayer")) {
        if (!(match.demangled.contains("renderLayer") && match.demangled.contains("LayerSurface")))
            continue;
        G_LAYER_HOOK = HyprlandAPI::createFunctionHook(PHANDLE, match.address, (void*)hkRenderLayer);
        if (G_LAYER_HOOK && G_LAYER_HOOK->hook()) {
            G_LAYER_ORIG = reinterpret_cast<RenderLayerFn>(G_LAYER_HOOK->m_original);
            break;
        }
        G_LAYER_HOOK = nullptr;
    }
    if (!G_LAYER_ORIG)
        HyprlandAPI::addNotification(PHANDLE, "[lucid-wash] renderLayer hook failed", CHyprColor{1, 0.2, 0.2, 1}, 5000);

    std::ofstream("/tmp/lucid-wash.log", std::ios::app)
        << "init hooked=" << (G_ORIG ? 1 : 0) << " layer=" << (G_LAYER_ORIG ? 1 : 0) << "\n";

    return {"lucid-wash", "Wallpaper wash for windows and shell layers", "Lucid", "0.2.0"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    if (G_HOOK) {
        HyprlandAPI::removeFunctionHook(PHANDLE, G_HOOK);
        G_HOOK = nullptr;
    }
    if (G_LAYER_HOOK) {
        HyprlandAPI::removeFunctionHook(PHANDLE, G_LAYER_HOOK);
        G_LAYER_HOOK = nullptr;
    }
}
