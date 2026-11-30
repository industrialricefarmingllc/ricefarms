from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Window:
    address: str = ""
    class_name: str = ""
    initial_class: str = ""
    title: str = ""
    pid: int = 0
    workspace: str = ""
    monitor: str = ""
    at: tuple[int, int] = (0, 0)
    size: tuple[int, int] = (0, 0)
    mapped: bool = True
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @classmethod
    def from_hypr(cls, data: dict[str, Any] | None) -> "Window | None":
        if not data or not data.get("address"):
            return None
        at = data.get("at") or [0, 0]
        size = data.get("size") or [0, 0]
        workspace = data.get("workspace") or {}
        return cls(
            address=str(data.get("address", "")),
            class_name=str(data.get("class", "") or ""),
            initial_class=str(data.get("initialClass", "") or ""),
            title=str(data.get("title", "") or ""),
            pid=int(data.get("pid", 0) or 0),
            workspace=str(workspace.get("name", "") if isinstance(workspace, dict) else workspace),
            monitor=str(data.get("monitor", "") or ""),
            at=(int(at[0]), int(at[1])),
            size=(int(size[0]), int(size[1])),
            mapped=bool(data.get("mapped", True)),
            raw=data,
        )


@dataclass
class Classification:
    """What the focused window means for the tracker."""

    kind: str  # "target" | "neutral" | "cancel"
    target_id: str = ""
    label: str = ""
    detail: str = ""
    auto: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def is_target(self) -> bool:
        return self.kind == "target"

    @property
    def is_neutral(self) -> bool:
        return self.kind == "neutral"


@dataclass
class Session:
    target_id: str
    label: str
    start: float
    last_interaction: float
    auto: bool = False

    def end(self, now: float, grace: float) -> float:
        if self.auto:
            return now
        return min(now, self.last_interaction + grace)
