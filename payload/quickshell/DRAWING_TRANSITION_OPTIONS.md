# Uninterrupted wallpaper drawing transition — options

The drawing runs in the shell's GUI thread. Shader rendering is already on Qt's
render thread, but QML animation state, palette updates, Dock/widget rebuilds,
video-player restarts and compositor-wide `hyprctl reload` all compete with it.
A real wallpaper switch runs those; a manual reveal does not.

## 1. Dedicated reveal process — implemented

Run the reveal in a second Quickshell process (`lucid-reveal.service`) with its
own event loop and render thread. The main shell owns no reveal surfaces. The
apply script talks to `lucid-reveal`; the reveal writes `ready`/`covered` and
leaves the main shell's palette/widget work deferred.

- No switch-duration cost: the reveal starts and closes on the same apply
  signals.
- Isolates QML stalls in the main shell from the drawing.
- Main shell watchers are driven by `~/.cache/quickshell/reveal-active`.
- Remaining shared failure mode: compositor-wide work such as `hyprctl reload`
  or the wallpaper apply itself can still stall every surface.

## 2. Pre-rendered drawing video — fallback

Render the drawing once per wallpaper/aspect into a video, play it on an
overlay with a hardware player in a separate process.

- Most bulletproof smoothness; playback is independent of QML entirely.
- Cost: offline render time and storage; needs a layer-shell-capable player.
- Can stop/hold the current frame when the apply is ready; no extra duration.

## 3. Freeze the main shell during the drawing — fallback

With the reveal in its own process, `SIGSTOP` the main Quickshell after the
paper cover is complete, then `SIGCONT` when the reveal closes.

- Guarantees the main shell cannot do GUI work during the drawing.
- The shell is covered, so its frozen surfaces are invisible.
- Needs a reliable resume watchdog; very hacky but effective.

## 4. Hyprland plugin / compositor shader — ultimate

Move the fullscreen drawing quad into the compositor render loop.

- Immune to shell process/QML stalls by construction.
- Needs a version-specific C++ Hyprland plugin and artifact texture loading.

## 5. Split switch work around the drawing

Move the wallpaper apply, `hyprctl reload`, Dock/widget rebuilds and theme
fanout outside the drawing window (during the grow/paper or after the fade).

- The reveal process/video runs uninterrupted; work overlaps the cover.
- If the work is slower than the cover, use paper rather than animated drawing
  for that part.

## 6. Nasty variants

- DRM overlay plane with pre-rendered frames.
- Two shells swapping roles (frozen display shell + worker shell).
- Nested Wayland compositor mirrored to the outputs.
- Wallpaper-daemon animation with windows/bar temporarily hidden.

## Current direction

Option 1 is implemented. If QML isolation is not enough, option 3 gives a
stronger guarantee; option 2 is the absolute fallback.
