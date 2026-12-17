from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .models import ProjectState

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECTS_DIR = BASE_DIR / "projects"
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)


def get_project_dir(project_id: str) -> Path:
    d = PROJECTS_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_clips_dir(project_id: str) -> Path:
    d = get_project_dir(project_id) / "clips"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_previews_dir() -> Path:
    d = PROJECTS_DIR / "_previews"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_project(state: ProjectState) -> None:
    now = datetime.now(timezone.utc).isoformat()
    if not state.created_at:
        state.created_at = now
    state.updated_at = now
    project_file = get_project_dir(state.id) / "project.json"
    tmp_file = project_file.with_suffix(".json.tmp")
    tmp_file.write_text(state.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp_file, project_file)


def load_project(project_id: str) -> Optional[ProjectState]:
    project_file = PROJECTS_DIR / project_id / "project.json"
    if not project_file.exists():
        return None
    data = json.loads(project_file.read_text(encoding="utf-8"))
    return ProjectState.model_validate(data)


def list_projects() -> list[ProjectState]:
    projects: list[ProjectState] = []
    if not PROJECTS_DIR.exists():
        return projects
    for item in PROJECTS_DIR.iterdir():
        if not item.is_dir() or item.name.startswith("_"):
            continue
        p = load_project(item.name)
        if p:
            projects.append(p)
    projects.sort(key=lambda x: x.updated_at or x.created_at, reverse=True)
    return projects


def delete_project(project_id: str) -> bool:
    d = PROJECTS_DIR / project_id
    if not d.exists():
        return False
    shutil.rmtree(d, ignore_errors=True)
    return True
