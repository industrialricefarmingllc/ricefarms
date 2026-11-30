# Lucid surface pattern

A palette-tinted seamless tile, drawn over the glass and under the content of
the shell's large surfaces.

## Files

| path | role |
|---|---|
| `~/.config/lucid/pattern.json` | policy (enabled, source, intensity, scale, opacity) |
| `~/.config/lucid/pattern-refresh.sh` | reads policy + matugen palette, writes the live pointer |
| `~/.config/lucid/pattern-tint.py` | recolours a monochrome motif and rasterizes a 512² PNG |
| `~/.cache/quickshell/pattern.json` | the live pointer Quickshell watches |
| `~/.cache/lucid/patterns/<hash>/tile.svg` | palette-tinted vector tile |
| `~/.cache/lucid/patterns/<hash>/tile.png` | 512×512 tile used by `Image.Tile` |
| `~/.config/quickshell/lucidui/PatternOverlay.qml` | screen-anchored, squircle-clipped overlay |
| `~/.config/lucid/patterns/default.svg` | placeholder motif; replace with the real default |

## Policy

```json
{
  "enabled": true,
  "provider": "default",
  "source": "",
  "intensity": 1.0,
  "scale": 128,
  "opacity": 0.1,
  "colour": "primary",
  "seam": "mirror"
}
```

- `source` — absolute path to your own SVG or PNG motif. Empty means the default.
  An SVG should be transparent and use `#ffffff` or `currentColor` for the
  visible geometry; the script recolours it from `matugen.json`.
- `colour` — which matugen role supplies the line colour (`primary`,
  `secondary`, `tertiary`, `on_surface`, …). `primary` flips between the light
  and dark tone with the palette, so contrast stays correct across wallpapers.
- `seam` — `mirror` takes the centre half of a raster motif and mirrors it four
  ways, so the tile wraps exactly even when the model leaves margins. SVG
  motifs ignore it.
- `scale` — screen pixels per tile (before the shell's UI scale).
- `opacity` — final texture opacity; 0.08–0.28 depending on line coverage.
- `enabled` — master switch. Set it false and restart the service to remove it.

For raster motifs the tint step normalises the luminance and flips bright-field
outputs, so white-on-black and black-on-white generations both become a
transparent line mask.

Apply a change:

```bash
systemctl --user start lucid-pattern.service
```

Or simply save `~/.config/lucid/pattern.json`; the path unit watches it.

## Automation

`lucid-pattern.path` watches `matugen.json`, `theme_mode` and the policy file.
A wallpaper change rewrites the palette, the path unit starts
`lucid-pattern.service`, and the service rebuilds the tile. Quickshell watches
`~/.cache/quickshell/pattern.json` and swaps the texture without restarting.

The tile filename contains a palette/motif hash, so a change always has a new
URL and Qt's image cache cannot serve a stale frame.

## Rendering

`PatternOverlay` is placed above the compositor glass and below the content.
It anchors each tile to the surface's window-space origin, so neighbouring
pills share one continuous field instead of each restarting the motif. It is
clipped with the same squircle curve as `SquircleRect`.

Current coverage:

- bar pills and expanded bar panels (`lucidbar/BarPill.qml`)
- the separate compact pill in popup/transform mode
- dock shell and the three split-dock islands (`luciddocks/Dock.qml`)
- launcher surface (`luciddocks/LucidLauncher.qml`)
- every desktop widget through the shared card chrome (`lucidwidgets/WidgetFrame.qml`)
- widget panel sheet, gallery tiles, placed-card rows, live previews and the
  per-widget options menu (`WidgetPanel.qml`, `PanelTile.qml`, `PanelRow.qml`,
  `WidgetPreview.qml`, `WidgetMenu.qml`)

Controls, buttons and accent-filled containers are deliberately excluded.

## Replacing the placeholder

The shipped `default.svg` is only a stand-in. Point `source` at your motif, or
replace `~/.config/lucid/patterns/default.svg` and run the service.
If you use an SVG with a real background, keep it transparent; the overlay
relies on the underlying surface/glass for the base colour.

## Repo layout

The runtime lives in the Lucid repo at `support/lucid/`:

- `pattern-refresh.sh`
- `pattern-tint.py`
- `pattern.json` (default policy; never overwrites an existing file)
- `patterns/default.svg`
- `pattern-README.md`

Installed copies land in `~/.config/lucid/`. Model weights are deliberately
outside the repo; the eventual Krea runner will take a model directory from
`LUCID_KREA_MODEL` or a config path, and the weights stay in
`~/Models/Krea-2-Turbo-NF4` (or wherever the user keeps them).

## Model provider

`provider` is reserved for the Krea 2 Turbo path. That provider will write a
seamless PNG (and its vectorized mask) into the same cache shape and update the
same `pattern.json`; no QML change will be needed. Until then, `default` is the
only provider and the shell always has a texture.

The runner is in `~/.config/lucid/krea/generate.sh` (repo:
`support/lucid/krea/`). It expects the model outside git:

```bash
export LUCID_KREA_MODEL=~/Models/Krea-2-Turbo-NF4
export LUCID_KREA_PYTHON=~/comfy-ui/local/ComfyUI/.venv-cu126/bin/python
~/.config/lucid/krea/generate.sh art-nouveau-roses
```

It streams text-encoder and transformer layers to the GPU one at a time, so the
live shell stays up; eight steps at 512 take about four minutes. The generated
motif lands in `~/.local/share/lucid/motifs/` and is tinted by
`pattern-refresh.sh` like the default SVG.

