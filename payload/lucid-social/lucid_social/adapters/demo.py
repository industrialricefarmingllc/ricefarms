"""A local source with hand-written content.

This is not filler: it is the reference implementation of the contract, the
fixture the widget is developed against, and the fallback that keeps the card
useful before any account is connected.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from .. import model
from ..config import Config
from .base import Adapter

ASSETS = Path(__file__).resolve().parents[2] / "demo-media"


def _uri(name: str) -> str:
    return (ASSETS / name).as_uri()


def _ago(minutes: int) -> str:
    return model.iso(model.utcnow() - dt.timedelta(minutes=minutes))


AUTHORS = {
    "ari": model.author(
        "ari",
        "@ari@lucid.local",
        "Ari",
        _uri("avatar-a.svg"),
        "https://example.com/@ari",
    ),
    "mira": model.author(
        "mira",
        "@mira@lucid.local",
        "Mira Chen",
        _uri("avatar-b.svg"),
        "https://example.com/@mira",
    ),
    "lucid": model.author(
        "lucid",
        "@lucid@lucid.local",
        "Lucid",
        _uri("avatar-c.svg"),
        "https://example.com/@lucid",
    ),
    "tess": model.author("tess", "@tess@lucid.local", "Tess", _uri("avatar-a.svg")),
    "hn": model.author("hn", "Hacker News", "Hacker News", "", "https://news.ycombinator.com"),
    "build": model.author("build", "#build-log", "Build room", _uri("avatar-c.svg")),
    "frame": model.author("frame", "@framebyframe", "Frame by Frame", _uri("avatar-b.svg")),
    "nexus": model.author("nexus", "Nexus Mods", "Nexus Mods", "", "https://www.nexusmods.com"),
    "sky": model.author("sky", "@sky.lucid.local", "Sky", _uri("avatar-b.svg")),
}


class DemoAdapter(Adapter):
    id = "demo"
    title = "Demo"
    glyph = "widgets"
    auth = "none"
    description = "Local sample content, for trying the card and the data format."
    docs = "docs/SOURCES.md#demo"

    def configured(self, config: Config) -> tuple[bool, str]:
        return True, ""

    def capabilities(self, config: Config) -> dict[str, bool]:
        return model.capabilities(like=True, comment=True, share=True, media=True, grouping=True)

    def streams(self, config: Config) -> list[dict[str, Any]]:
        return [
            self.stream("for_you", "For you", subtitle="A mixed sample of every shape", kind="home"),
            self.stream("new", "New", subtitle="Everything, newest first", kind="new"),
            self.stream("following", "Following", subtitle="People and rooms you follow", kind="following"),
            self.stream("slow", "Slow feed", subtitle="One quiet post", kind="feed"),
        ]

    def _all(self) -> list[dict[str, Any]]:
        caps = model.capabilities(like=True, comment=True, share=True, media=True, grouping=True)
        no_like = model.capabilities(like=False, comment=False, share=True, media=True)
        items = [
            model.item(
                "demo/aurora",
                self.id,
                AUTHORS["ari"],
                "Walked out after the rain and the whole valley was glowing. The desktop wallpaper "
                "does not do it justice.\n\nTwo frames, no crop — that is the point of the card.",
                _ago(12),
                url="https://example.com/posts/aurora",
                media_list=[
                    model.media("image", _uri("aurora.svg"), width=1600, height=900, alt="Green and violet aurora over dark mountains"),
                    model.media("image", _uri("desk.svg"), width=1200, height=1200, alt="A warm desk with a monitor and a lamp"),
                ],
                stats_obj=model.stats(likes=128, comments=3, reposts=14),
                liked=False,
                capabilities_obj=caps,
                stream_ids=[self.sid("for_you"), self.sid("new"), self.sid("following")],
                ref={"demo_id": "aurora"},
            ),
            model.item(
                "demo/morning",
                self.id,
                AUTHORS["mira"],
                "The light this morning made the kitchen look like a render. I am not complaining.",
                _ago(38),
                url="https://example.com/posts/morning",
                media_list=[
                    model.media("image", _uri("poster.svg"), width=1280, height=720, alt="A peach sun over a dark shoreline"),
                ],
                stats_obj=model.stats(likes=54, comments=1, reposts=2),
                liked=True,
                capabilities_obj=caps,
                stream_ids=[self.sid("for_you"), self.sid("new"), self.sid("following")],
                ref={"demo_id": "morning"},
            ),
            model.item(
                "demo/video",
                self.id,
                AUTHORS["lucid"],
                "A short clip from the release build. Media is fitted, never cropped, so a "
                "portrait video stays portrait inside the feed.",
                _ago(54),
                url="https://example.com/posts/video",
                media_list=[
                    model.media(
                        "video",
                        "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4",
                        thumbnail_url=_uri("poster.svg"),
                        width=1280,
                        height=720,
                        duration_ms=5000,
                        mime="video/mp4",
                        title="flower.mp4",
                    )
                ],
                stats_obj=model.stats(likes=310, comments=4, reposts=22),
                liked=False,
                capabilities_obj=caps,
                stream_ids=[self.sid("for_you"), self.sid("new")],
                ref={"demo_id": "video"},
            ),
            model.item(
                "demo/notes",
                self.id,
                AUTHORS["tess"],
                "Release notes for the first cut, attached as a file. Files get a card of their "
                "own and open in whatever the desktop uses.",
                _ago(74),
                url="https://example.com/posts/notes",
                media_list=[
                    model.media(
                        "file",
                        _uri("release-notes.txt"),
                        mime="text/plain",
                        size_bytes=(ASSETS / "release-notes.txt").stat().st_size,
                        filename="release-notes.txt",
                        title="lucid-social 0.1 — release notes",
                    )
                ],
                stats_obj=model.stats(likes=19, comments=0),
                liked=False,
                capabilities_obj=caps,
                stream_ids=[self.sid("for_you"), self.sid("new")],
                ref={"demo_id": "notes"},
            ),
            model.item(
                "demo/thread",
                self.id,
                AUTHORS["build"],
                "The widget is up on the second monitor. Feed merges cleanly and the source picker "
                "remembers what each card had on.",
                _ago(96),
                kind="thread",
                url="https://example.com/posts/build-thread",
                stats_obj=model.stats(likes=7, comments=3),
                liked=False,
                capabilities_obj=caps,
                stream_ids=[self.sid("for_you"), self.sid("following")],
                ref={"demo_id": "thread"},
            ),
            model.item(
                "demo/hn",
                self.id,
                AUTHORS["hn"],
                "A single-file social feed with a canonical data format",
                _ago(110),
                title="A single-file social feed with a canonical data format",
                url="https://news.ycombinator.com/item?id=00000000",
                stats_obj=model.stats(likes=None, comments=86, score=241),
                capabilities_obj=no_like,
                stream_ids=[self.sid("for_you"), self.sid("new")],
                ref={"demo_id": "hn"},
            ),
            model.item(
                "demo/youtube",
                self.id,
                AUTHORS["frame"],
                "Designing a feed that does not fight its own media",
                _ago(180),
                title="Designing a feed that does not fight its own media",
                url="https://example.com/watch",
                media_list=[
                    model.media(
                        "video",
                        "https://example.com/watch",
                        thumbnail_url=_uri("desk.svg"),
                        width=1200,
                        height=675,
                        duration_ms=642000,
                        title="Designing a feed that does not fight its own media",
                    )
                ],
                stats_obj=model.stats(likes=1200, comments=94),
                capabilities_obj=model.capabilities(like=False, comment=True),
                stream_ids=[self.sid("following")],
                ref={"demo_id": "youtube"},
            ),
            model.item(
                "demo/nexus",
                self.id,
                AUTHORS["nexus"],
                "Lucid UI Overhaul — hot file of the week",
                _ago(240),
                title="Lucid UI Overhaul",
                url="https://example.com/mods/lucid-ui",
                media_list=[
                    model.media("image", _uri("poster.svg"), width=1280, height=720, alt="Mod cover art"),
                    model.media(
                        "file",
                        _uri("release-notes.txt"),
                        mime="text/plain",
                        filename="Lucid UI Overhaul-1.2.0.zip",
                        size_bytes=18432000,
                        title="Lucid UI Overhaul 1.2.0",
                    ),
                ],
                stats_obj=model.stats(likes=440, comments=None, score=440),
                capabilities_obj=model.capabilities(like=False, comment=False),
                stream_ids=[self.sid("following")],
                ref={"demo_id": "nexus"},
            ),
            model.item(
                "demo/bluesky",
                self.id,
                AUTHORS["sky"],
                "A feed is a lens, not a firehose. This card is doing the reading for me today.",
                _ago(300),
                url="https://example.com/posts/sky",
                media_list=[
                    model.media("image", _uri("aurora.svg"), width=1600, height=900, alt="Aurora"),
                ],
                stats_obj=model.stats(likes=61, comments=2, reposts=9),
                liked=False,
                capabilities_obj=caps,
                stream_ids=[self.sid("following")],
                ref={"demo_id": "bluesky"},
            ),
            model.item(
                "demo/slow",
                self.id,
                AUTHORS["ari"],
                "Slow afternoon. One post is enough.",
                _ago(720),
                stats_obj=model.stats(likes=3, comments=0),
                liked=False,
                capabilities_obj=caps,
                stream_ids=[self.sid("slow")],
                ref={"demo_id": "slow"},
            ),
        ]
        return items

    def fetch(self, stream: dict[str, Any], config: Config, limit: int = 40, before: str = "", before_id: str = "") -> list[dict[str, Any]]:
        name = stream["id"].split("/", 1)[-1]
        items = [i for i in self._all() if stream["id"] in i.get("stream_ids", [])]
        if name == "new":
            items.sort(key=lambda i: model.sort_key(i["created_at"]), reverse=True)
        elif name == "following":
            items = [i for i in items if i["author"]["id"] in ("ari", "mira", "build", "frame", "nexus", "sky")]
        for item in items:
            if item.get("comments_preview") or not item["stats"].get("comments"):
                continue
            item["comments_preview"] = self.thread(item, config, 2)
        return items[:limit]

    def thread(self, item: dict[str, Any], config: Config, limit: int = 60) -> list[dict[str, Any]]:
        comments = {
            "demo/aurora": [
                (1, "mira", "The second frame is unreal. Is that the new depth wallpaper?", 0, 10),
                (2, "ari", "No, just a slow shutter and a very patient valley.", 1, 8),
                (3, "lucid", "Saving this one for the preset wall.", 0, 6),
            ],
            "demo/morning": [(1, "tess", "It absolutely looks like a render.", 0, 36)],
            "demo/video": [
                (1, "mira", "The aspect ratio survives the card resize — nice.", 0, 50),
                (2, "tess", "What happens with a portrait clip?", 0, 44),
                (3, "lucid", "It stays portrait and the card grows a scrollbar if it must.", 2, 39),
                (4, "ari", "That is the right trade.", 0, 30),
            ],
            "demo/thread": [
                (1, "mira", "Check the Discord source; grouping matters more than the API here.", 0, 90),
                (2, "tess", "The source picker kept my toggles across a shell restart.", 0, 84),
                (3, "lucid", "That is opts per widget, not global state.", 0, 80),
            ],
            "demo/bluesky": [
                (1, "lucid", "A lens is the right metaphor.", 0, 290),
                (2, "ari", "Agreed, especially once you can mute a whole source from the card.", 0, 280),
            ],
            "demo/youtube": [
                (index, ["mira", "tess", "lucid"][index % 3], text, 0, 170 - index * 2)
                for index, text in enumerate(
                    [
                        "The no-crop rule is doing a lot of work here.",
                        "Would love to see this with a vertical video.",
                        "The file card is a nice touch.",
                    ]
                )
            ],
            "demo/nexus": [
                (1, "tess", "The update is worth it just for the source picker.", 0, 230),
            ],
        }
        out: list[dict[str, Any]] = []
        for cid, author_id, body, depth, minutes in comments.get(item["id"], []):
            out.append(
                model.comment(
                    f"{item['id']}#c{cid}",
                    item["id"],
                    AUTHORS[author_id],
                    body,
                    _ago(minutes),
                    parent_id=f"{item['id']}#c1" if depth else item["id"],
                    depth=depth,
                    stats_obj=model.stats(likes=max(1, 10 - cid), comments=0),
                    liked=False,
                    capabilities_obj=model.capabilities(like=True, comment=True),
                    grouped=item.get("kind") == "thread",
                    ref={"comment_id": f"demo-{cid}"},
                )
            )
        return out[:limit]

    def post_comment(
        self,
        item: dict[str, Any],
        body: str,
        config: Config,
        reply_to: str = "",
        images: list[str] | None = None,
    ) -> dict[str, Any]:
        return model.comment(
            f"{item['id']}#local-{int(model.utcnow().timestamp() * 1000)}",
            item["id"],
            model.author("you", "@you@lucid.local", "You"),
            body,
            model.utcnow(),
            parent_id=reply_to or item["id"],
            depth=1 if reply_to else 0,
            capabilities_obj=model.capabilities(like=True, comment=True),
            pending=False,
            ref={"demo_id": "local"},
        )

    def set_like(self, item: dict[str, Any], on: bool, config: Config) -> bool:
        return bool(on)
