from __future__ import annotations

import glob
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Iterable

from .model import Window
from .util import norm_title


@dataclass
class ZedMatch:
    project: str
    path: str
    title: str
    verified: bool = False


def _parse_paths(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x) for x in value if x]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("[") or text.startswith('"'):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return [str(x) for x in parsed if x]
                if isinstance(parsed, str):
                    return [parsed]
            except ValueError:
                pass
        return [text]
    return [str(value)]


class ZedInspector:
    def __init__(self, projects: Iterable[Any]) -> None:
        self.projects: list[dict[str, str]] = []
        for project in projects:
            if isinstance(project, dict):
                path = str(project.get("path") or project.get("name") or "")
                name = str(project.get("name") or os.path.basename(path.rstrip("/")))
            else:
                path = str(project)
                name = os.path.basename(path.rstrip("/"))
            if not path:
                continue
            self.projects.append({"path": path.strip("/"), "name": name})
        self._db_paths: tuple[float, list[str]] = (0.0, [])
        self._db_paths_loaded = False

    def _database_files(self) -> list[str]:
        base = os.path.expanduser("~/.local/share/zed/db")
        return sorted(glob.glob(os.path.join(base, "*", "db.sqlite")))

    def open_workspace_paths(self, max_age: float = 30.0) -> list[str]:
        now = time.time()
        if self._db_paths_loaded and now - self._db_paths[0] < max_age:
            return self._db_paths[1]

        paths: list[str] = []
        for db_path in self._database_files():
            try:
                connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
                try:
                    cursor = connection.execute("SELECT paths, identity_paths FROM workspaces")
                    for row in cursor.fetchall():
                        for value in row:
                            paths.extend(_parse_paths(value))
                finally:
                    connection.close()
            except (sqlite3.Error, OSError):
                continue
        self._db_paths = (now, paths)
        self._db_paths_loaded = True
        return paths

    @staticmethod
    def _matches_project(path: str, project: str) -> bool:
        clean = path.replace("\\", "/").rstrip("/")
        project = project.strip("/")
        return clean == project or clean.endswith("/" + project)

    @staticmethod
    def _title_matches(title: str, project: dict[str, str]) -> bool:
        title = norm_title(title)
        if not title:
            return False
        lowered = title.casefold()
        path = project["path"].casefold()
        name = project["name"].casefold()
        if not name:
            return False
        if lowered == name or path in lowered:
            return True
        # Zed titles are usually "project — file" or just the project name.
        # Word-ish boundaries keep "web" from matching "webview".
        pattern = r"(?<![a-z0-9_.-])" + re.escape(name) + r"(?![a-z0-9_.-])"
        return bool(re.search(pattern, lowered))

    def match(self, window: Window, class_regex: str) -> ZedMatch | None:
        cls = window.class_name or ""
        if not re.search(class_regex, cls):
            return None
        title = norm_title(window.title)
        if not title:
            return None
        workspace_paths = self.open_workspace_paths()

        for project in self.projects:
            if not self._title_matches(title, project):
                continue
            verified = any(self._matches_project(path, project["path"]) for path in workspace_paths)
            return ZedMatch(
                project=project["name"],
                path=project["path"],
                title=title,
                verified=verified,
            )
        return None
