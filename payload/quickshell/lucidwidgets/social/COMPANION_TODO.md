# Social companion widget — design and TODO

A small companion card that follows **one person** from the Social feed, shows
whether they are online and how many of their posts are unread, and jumps to
their profile in the main Social widget.

Working name: **Social Person** (`socialuser` / `SocialuserWidget.qml`).
Size: **68 × 68** — four of these plus the standard 16 px widget snap gaps
fill the 320 × 320 footprint of one ordinary card (`4 × 68 + 3 × 16 = 320`),
and a 2 × 2 grid fills a 152 px quarter card (`2 × 68 + 16 = 152`).

---

## Product decisions (open questions answered)

### States

- **No selection**: a squircle tile containing the source icon of the last
  selected source. If there has never been a selection, use the first enabled
  source published by the Social host. If no host/source exists, use a
  neutral `hub`/`person` glyph. Clicking anywhere opens the person picker.
- **Selected**: the person's avatar fills the tile. Clicking the **avatar**
  opens their profile. Clicking the **unread badge** opens the profile and
  marks the person seen. Clicking the **background** (anywhere not the avatar
  or badge) opens the picker to change person.
- Hovering the background shows a pointer and a "Change person" tooltip.
- No separate source-selection step: the picker is grouped by source and lists
  people across every source the host is listening to.

### Which person is selected

- The selection is **per card**, stored in that card's own options. Two
  companion cards can follow different people, and one card keeps its choice
  across wallpapers.
- The global store only keeps the seen timestamps and the live people/sources;
  it never forces two cards to the same person.
- Selecting the same person again is a no-op (closes the picker, keeps seen
  state).

### Which Social widget serves the companion

- Each Social card publishes its live feed authors to a global singleton.
- The companion asks the **Social card on its own screen** that was most
  recently hovered/used to open the picker. If none has been used, use the first
  live Social card on that screen.
- If no Social card exists on that screen, the companion keeps showing the
  stored person (offline style, no unread) and clicking shows the hint
  "Add a Social card to choose people". It never opens a picker on an
  offscreen card.
- The picker aggregates people from **all live Social cards on that screen**,
  deduped by source + user id/handle. Each person remembers the card that
  published them; that card is preferred for status/unread and for opening the
  profile. If it is gone, any host that still knows the person can serve the
  profile request; otherwise the stored author/ref is enough to open a profile.

### Online

- **Discord**: use the gateway presence map (online/idle/dnd all count as
  online; offline is offline). If the person has no presence entry (e.g. the
  gateway cannot see that guild), fall back to the 24 h rule below.
- **Every other source**: online when the person's latest known post is within
  the last **24 hours**.
- Until the host has published a status, show the **offline** treatment (never
  flash green on start-up).
- If the host disappears, keep the last status for a short grace period, then
  fall back to offline/unknown rather than showing stale "online" forever.

### Unread

- Unread = number of **top-level posts** by that person, in the host's loaded
  feed, with `created_at > seen[personKey]`.
- Replies/comments do not count. Posts already counted do not count again.
- The badge is hidden at 0; shows 1–99; shows `99+` above 99.
- `seen[personKey]` is an ISO timestamp stored globally.
- Seen is updated when:
  - a person is selected: `seen = latest post time at selection` (or now when
    they have no posts), so old posts are not suddenly unread;
  - the avatar or badge opens their profile;
  - the main Social widget opens that same person's profile from anywhere;
  - the companion is on the profile of that person and the user explicitly
    marks it seen (future affordance; not in the first pass).
- Unread counts are local-only; nothing is sent to a server.

### Spatial avatar effect (fake 3D)

The shell already has a depth-parallax wallpaper camera (`SpatialSurface`,
`SpatialShake`, `SpatialPointer`). The companion avatar gets the same idea at
card scale, not a per-avatar depth model:

- Use the existing `spatial_parallax.frag.qsb` shader on the avatar texture,
  with a **synthetic radial depth map** (center near, edges far) so the face
  stays steadier and the edges parallax.
- Camera input = local pointer position inside the 68 px card + an idle
  orbit (the same ~20 s, 0.2125-radius circle and pointer gain 0.33 as the
  wallpaper). Prefer `SpatialShake.lookX/lookY` when it is running so the avatar
  and wallpaper breathe together; otherwise run a local copy of the orbit.
- Add a very small card tilt/scale from the same look vector, so the effect
  reads at avatar size. No real mesh and no depth-engine dependency.
- **Off when `Prefs.spatialWallpapers` is false**: hide the shader, show the
  flat avatar, stop the idle timer, reset the camera. Also stop when the card
  is not live, when `Prefs.motionScale <= 0`, or when the pointer is dragging a
  card.
- The online/offline saturation, border and halo remain outside the shader so
  their colors are not shifted.
- Fall back to the plain avatar if the shader fails to load; never hide the
  person.

### Visual specification

- 68 × 68 card, existing widget frame/card surface.
- Source state: a 36 px circle (`Theme.surfaceHigh`) with the same
  `IconButton` the main Social card uses for its source button (`hub`, hover
  tint, ripple, jelly, press radius).
- Avatar ~39 px. **Circular by default** (`radius = size / 2`, smoothing 0);
  on press it morphs to a squircle (`radius = size * 0.32`,
  `Prefs.squircleF`) with the same Jelly/StateLayer/0.92 content scale as the
  source icon.
- **1.5 px outline** around the avatar, using the same radius and smoothing as
  the clip:
  - online: `Theme.success` (green);
  - offline: `Qt.darker(Theme.primary, 1.35)` (matugen primary, slightly
    darker).
- Offline avatar saturation: **−0.5** via `MultiEffect` (50 % less saturated);
  online: 0.
- Transition between online/offline: Material 3 expressive, border color +
  saturation + a tiny avatar scale (1.0 → 1.03 → 1.0), `Theme.durDefaultSpatial`
  / `Theme.curveDefaultSpatial` and `Theme.curveEffects`.
- Online outline animation: a soft halo behind the border breathing opacity
  and scale on a ~2.8 s loop. Stop it when offline, when
  `Prefs.motionScale <= 0`, or when the card is not live.
- Unread badge: top-right, 14 px circle, `Theme.primary` fill, on-primary text,
  tabular figures, 1 px surface-colored ring. Scale/pop when the count changes.
  Click opens profile and marks seen.
- Spatial camera: only the picture inside the fixed circular clip tilts/scales;
  the container, outline and badge stay put. `Prefs.spatialWallpapers` off
  resets it.
- Profile handoff: the avatar flies from the card to the profile header, the
  real profile face stays invisible until the flight has landed and its
  full-resolution image has decoded.
- Accessibility: motion obeys `Prefs.motionScale`; the online state is also
  conveyed by the outline color, not only by animation.

### Data sources

- A new root singleton `SocialCompanion.qml` (auto-imported like `Prefs`)
  owns:
  - global `selected` person + `seen` map, persisted to
    `~/.config/quickshell/lucidwidgets/social-companion.json`;
  - transient `users` list, `sources` list, `hostUid`, `pickerOpen`,
    `selectedOnline`, `selectedUnread`;
  - signals `pickerRequested(screen)`, `profileRequested(person, screen)`,
    `markSeen(person)`.
- Host Social cards publish:
  - `publishPeople(hostUid, screen, people, sources)` on feed changes
    (debounced ~200 ms);
  - `publishStatus(hostUid, key, online, unread, latestAt)` when the selected
    person's status/unread changes;
  - presence map for Discord, polled every ~15 s while a companion is live
    and the selected person is Discord (and while the picker is open).
- New service command `lucid-social presence --json --source discord
  [--account slug]` reads the gateway `presence.json` and returns
  `{schema, schema_version, users:{id:status}, dms:{channel:user}}`.
  No network. The host falls back to the 24 h rule for ids missing from it.
- People objects:
  ```json
  {
    "key": "discord:1197…",
    "source": "discord",
    "id": "1197…",
    "handle": "ame",
    "display_name": "ame",
    "avatar_url": "https://…",
    "profile_url": "",
    "hostUid": "w193",
    "account": "cherry",
    "channel_id": "1244…",
    "guild_id": "",
    "latest_at": "2026-11-21T…Z",
    "latest_item": { "id": "…", "ref": {…}, "author": {…} }
  }
  ```
- `key = source + ":" + (id || handle)` lowercased.
- Sources objects: `{id, title, glyph, color, account}` for the picker and the
  source-icon state.
- Persistence file:
  ```json
  {
    "version": 1,
    "selected": { person fields },
    "seen": { "discord:1197…": "2026-11-20T…Z" }
  }
  ```
  Written atomically; malformed file resets to empty. Keep at most 50 seen
  entries (oldest pruned).

---

## Implementation checklist

### Phase 0 — plan
- [x] Write this document and answer the usability questions above.
- [ ] Confirm the working name (`Social Person` / `socialuser`).

### Phase 1 — global companion state
- [ ] Add `SocialCompanion.qml` root singleton with FileView-backed global JSON.
- [ ] Add `selected`, `seen`, `people`, `sources`, `hostUid`, `pickerOpen`,
      `selectedOnline`, `selectedUnread`.
- [ ] Add `select(person)`, `markSeen(person)`, `requestPicker(screen)`,
      `requestProfile(person, screen)`, `publishPeople(...)`,
      `publishStatus(...)`.
- [ ] Atomic writes, versioned file, pruning, malformed-file recovery.
- [ ] Keep transient data out of the persisted file.

### Phase 2 — service presence
- [x] Add `SocialService.presence(source, account)` reading `live.presence`.
- [x] Add `lucid-social presence --json --source discord [--account]`.
- [x] Add a schema/docs row and a network-free unit test with a temp presence
      file.
- [x] Ensure the gateway presence intent path still works; fallback is the 24 h
      rule, not an error.

### Phase 3 — companion card
- [x] Add `lucidwidgets/SocialuserWidget.qml` (68 × 68).
- [x] Add catalogue entry `socialuser` / `face` / 68 × 68, fixed size,
      options hidden, no resize.
- [x] Source-icon state with the main card's `hub` glyph and squircle tile.
- [x] Avatar state with squircle clip, 1.5 px outline, saturation −0.5 offline.
- [x] Spatial avatar shader with radial depth map, local pointer + idle orbit,
      and flat fallback when `Prefs.spatialWallpapers` is off.
- [x] Online/offline border color + M3 expressive transition.
- [x] Online halo loop, gated by `Prefs.motionScale` and `w.live`.
- [x] Unread badge with 0/1–99/99+ behavior, pop animation.
- [x] Click routing: avatar → profile + mark seen; badge → profile + mark seen;
      background → picker.
- [x] Hover tint/ripple + spring scale on the avatar; pointer cursor; no host
      hint label at this size.
- [x] Preview/sample person for the widget gallery.

### Phase 4 — picker in the main Social widget
- [x] Add `lucidwidgets/social/SocialUserPicker.qml`, styled like the source
      picker, z above feed/detail.
- [x] Header, grouped-by-source list, source glyphs, avatar, online dot,
      unread count. The card's header search drives the filter, so there is no
      second search field.
- [x] Opaque surface panel; feed/detail/new-post hide while open, so it reads
      as a switched view rather than a transparent overlay.
- [x] Empty state (and the feed's own loading state above it).
- [x] Esc/back closes; click selects; keyboard arrows/Enter.
- [x] Host gating by `SocialCompanion.pickerOpen` + screen + last-active uid.
- [x] Do not disturb feed scroll; restore focus/scroll after close.
- [x] Publish sources/people from the host while the picker is open.

### Phase 5 — host data and status
- [x] Add `companionPeople()` to SocialWidget: dedupe `w.items`, skip the
      local `me`/`You` author, carry author/ref/account/latest.
- [x] Publish on feed changes, source changes, stream toggles, profile return.
- [x] Compute unread for the selected person from `w.items` and publish.
- [x] Compute online: Discord presence map (poll 15 s) else latest post 24 h.
- [x] Mark seen when `openProfile` matches the selected person.
- [x] Profile request handler: call `openProfile(author, source, context)` on the
      correct host; if the host is missing, keep the stored person and hint.
- [x] Keep the companion's status updated while its card is live; stop polling
      when not live.

### Phase 6 — verification
- [x] QML lint, `130` tests, `check-widget.sh`.
- [x] Add IPC diagnostics to `SocialuserWidget` (`state`: selected, online,
      unread, seen, host).
- [x] Live checks:
  - no selection opens the picker through the source tile;
  - pick a Discord person: online state and unread baseline are published;
  - pick an X/HN person: online only if they posted in 24 h;
  - simulate a new post (`markOld` + host publish): unread becomes 1;
  - open the profile from the avatar: profile opens and unread clears;
  - two companion copies share the same selected person and seen state;
  - restart the shell: selection and seen state survive.
- [ ] Test with `Prefs.motionScale = 0` (no pulse, no transition overshoot).
- [x] Toggle `Prefs.spatialWallpapers`: the avatar goes flat instantly/quickly,
      idle motion stops, and turning it back on restores the camera without a
      reload.
- [x] Confirm the idle camera moves while the pointer is parked.
- [ ] Move the pointer inside the card: the avatar parallaxes toward it; leave
      the card and confirm it eases back to neutral.
- [ ] Check the 68 × 68 layout at interface scales 1 and 1.25.
- [ ] Remove the Social host: offline styling and hint, no crash.

### Phase 7 — docs
- [x] Add a row to `docs/SOURCES.md`/schema for the presence command.
- [ ] Add a note to `lucid-shell/AGENTS.md` (widget type, global store,
      host/picker protocol).
- [x] Update this checklist as items land.

---

## Known limitations / later

- Unread counts come from the host's loaded feed. A person whose posts are not
  in the feed shows 0 until the feed contains them. A future `user-posts`
  service query can make this exact without scraping profiles.
- Presence is best-effort. Discord guild presence depends on the gateway's
  privileged presence intent; missing entries use the 24 h rule.
- One global selection is shared by every companion instance. Per-wallpaper
  overrides are intentionally not supported in v1.
- The companion is a normal card, not forced onto every wallpaper. Its state is
  global, so copies on different wallpapers stay in sync.
- The picker aggregates people from the live Social cards on the companion's
  screen. A person from a source not currently loaded appears after that source
  refreshes.
