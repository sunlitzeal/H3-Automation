# -*- coding: utf-8 -*-
"""项目持久化：剧本、解析结果、匹配结果、运行状态。"""
from __future__ import annotations

import json
import logging
import os
import threading
import tempfile
from pathlib import Path
import time
import uuid


class StateStorageError(OSError):
    """The last committed state remains valid, but could not be read or replaced."""


class ProjectStore:
    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)
        os.makedirs(os.path.join(root, "_thumbs"), exist_ok=True)
        self._locks: dict[str, threading.RLock] = {}
        self._gl = threading.Lock()
        self.generated_project_ids: set[str] = set()

    def _lock(self, pid: str) -> threading.RLock:
        with self._gl:
            if pid not in self._locks:
                self._locks[pid] = threading.RLock()
            return self._locks[pid]

    def _path(self, pid: str, name: str) -> str:
        return os.path.join(self.root, pid, name)

    # ── 项目 ──
    def asset_revision(self, pid: str) -> str:
        path = self._path(pid, "asset_directory.json")
        return str(os.stat(path).st_mtime_ns) if os.path.isfile(path) else ""

    def asset_config(self, pid: str, defaults: dict) -> dict:
        binding = self.load_json(pid, "asset_directory.json")
        if binding is None:
            return defaults
        return {**defaults, **binding, "project_assets": True}

    def project_director(self, pid: str, directory: Path | None = None) -> str:
        folder = directory if directory is not None else Path(self.root, pid)
        if ((folder / "director.new").is_file() or (folder / "automatic_import.json").is_file()
                or pid in self.generated_project_ids):
            return "new"
        return "classic"

    def create(self, script_path: str, parser, asset_binding=None, *, director: str = "classic") -> dict:
        pid = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        os.makedirs(self._path(pid, ""), exist_ok=True)
        shutil_copy(script_path, self._path(pid, "script" + os.path.splitext(script_path)[1]))
        storyboard = parser(script_path)
        if asset_binding is not None:
            self.save_json(pid, "asset_directory.json", asset_binding)
        if director == "new":
            Path(self._path(pid, "director.new")).touch()
        self.save_json(pid, "matches.json", {"overrides": {}})
        self.save_json(pid, "state.json", {
            "status": "idle", "current_block": None, "blocks": {}, "log": [],
            "created": time.time(), "settings": {},
        })
        self.save_json(pid, "storyboard.json", storyboard)
        return {"id": pid, "storyboard": storyboard}

    def replace_storyboard(self, pid: str, raw: bytes, **documents) -> None:
        """Stage all files before replacing the project records."""
        root = Path(self.root, pid)
        with self._lock(pid), tempfile.TemporaryDirectory(dir=root) as workspace:
            staging = Path(workspace)
            files = {
                name + ".json": json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
                for name, data in documents.items()
            }
            files["script.md"] = raw
            for name, data in files.items():
                (staging / name).write_bytes(data)
                current = root / name
                if current.exists():
                    shutil_copy(current, staging / (name + ".old"))
            installed = []
            try:
                for name in files:
                    os.replace(staging / name, root / name)
                    installed.append(name)
            except OSError:
                for name in reversed(installed):
                    backup = staging / (name + ".old")
                    if backup.exists():
                        os.replace(backup, root / name)
                    else:
                        (root / name).unlink()
                raise

    def list_projects(self, director: str | None = None) -> list[dict]:
        out = []
        for d in sorted(os.listdir(self.root)):
            p = self._path(d, "storyboard.json")
            if os.path.isfile(p) and (director is None or self.project_director(d) == director):
                sb = self.load_json(d, "storyboard.json")
                st = self.get_state(d)
                out.append({
                    "id": d, "title": sb.get("title", d),
                    "total_seconds": sb.get("total_seconds"),
                    "total_shots": sb.get("total_groups") if sb.get("format") == "h3_markdown" else sb.get("total_shots"),
                    "status": st.get("status"), "created": st.get("created"),
                })
        return out

    # ── JSON IO ──
    @staticmethod
    def _write_json(destination: str, data):
        directory = os.path.dirname(destination)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=directory, suffix=".tmp", delete=False
            ) as pending:
                tmp = pending.name
                json.dump(data, pending, ensure_ascii=False, indent=2)
            # Windows may temporarily deny replacement when another process has
            # either file open without delete sharing (for example a file scanner).
            for delay in (0.04, 0.08, 0.16, 0.32, 0.64, 1.0, 1.0, None):
                try:
                    os.replace(tmp, destination)
                    return
                except PermissionError as error:
                    if delay is None or getattr(error, "winerror", None) not in (5, 32, 33):
                        raise
                    time.sleep(delay)
        finally:
            if tmp:
                try:
                    Path(tmp).unlink(missing_ok=True)
                except OSError:
                    logging.getLogger(__name__).warning("Could not remove temporary file %s", tmp)

    def save_json(self, pid: str, name: str, data):
        os.makedirs(self._path(pid, ""), exist_ok=True)
        with self._lock(pid):
            self._write_json(self._path(pid, name), data)

    @staticmethod
    def _read_json(path: str, default):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default

    def load_json(self, pid: str, name: str, default=None):
        try:
            with self._lock(pid):
                return self._read_json(self._path(pid, name), default)
        except (OSError, ValueError):
            return default

    # ── 状态 ──
    def get_state(self, pid: str, *, strict=False) -> dict:
        default = {"status": "idle", "blocks": {}, "log": []}
        if not strict:
            return self.load_json(pid, "state.json", default)
        try:
            with self._lock(pid):
                return self._read_json(self._path(pid, "state.json"), default)
        except (OSError, ValueError) as error:
            raise StateStorageError(f"读取项目状态失败: {error}") from error

    def update_state(self, pid: str, mutate):
        """线程安全地改状态：mutate(state_dict)。"""
        with self._lock(pid):
            st = self.get_state(pid, strict=True)
            mutate(st)
            try:
                self._write_json(self._path(pid, "state.json"), st)
            except OSError as error:
                raise StateStorageError(f"保存项目状态失败: {error}") from error
            return st

    def log(self, pid: str, msg: str):
        def m(st):
            st.setdefault("log", []).append("[%s] %s" % (time.strftime("%H:%M:%S"), msg))
            st["log"] = st["log"][-400:]
        try:
            self.update_state(pid, m)
        except StateStorageError as error:
            logging.getLogger(__name__).warning("%s [%s] %s", error, pid, msg)

    # ══════════ 回收站 ══════════
    def _trash_root(self) -> str:
        p = os.path.join(self.root, "_trash")
        os.makedirs(p, exist_ok=True)
        return p

    def _trash_entry(self, tid: str) -> str:
        root = Path(self._trash_root()).resolve()
        entry = root / tid
        if tid in ("", ".", "..") or Path(tid).name != tid or entry.resolve().parent != root:
            raise ValueError("回收站条目无效")
        return str(entry)

    def trash_project(self, pid: str, purge_videos: bool = False) -> dict:
        """Move the project and selected owned files into a reversible trash entry."""
        import shutil
        from .project_media import project_videos

        with self._lock(pid):
            src = Path(self.root, pid)
            if not src.is_dir():
                raise RuntimeError("项目目录不存在")
            tid = time.strftime("%Y%m%d_%H%M%S") + "_" + pid.split("_")[-1] + "_" + uuid.uuid4().hex[:6]
            dst = Path(self._trash_entry(tid))
            title = (self.load_json(pid, "storyboard.json") or {}).get("title", pid)
            director = self.project_director(pid)
            out_dir = self._read_json(str(Path(self.root).parent / "config.json"), {}).get("output_dir")
            videos = set()
            if purge_videos:
                videos = set(project_videos(self, src, out_dir, pid))
                other_projects = [(p, p.name) for p in Path(self.root).iterdir()
                                  if p != src and (p / "storyboard.json").is_file()]
                for item in self.list_trash():
                    other_projects.append((Path(self._trash_entry(item["tid"])) / "project", item["pid"]))
                for folder, owner in other_projects:
                    if videos:
                        videos.difference_update(project_videos(self, folder, out_dir, owner))
            dst.mkdir()
            vdir = dst / "videos"
            vdir.mkdir()
            moved = []
            try:
                for number, source in enumerate(sorted(videos), 1):
                    name = f"{number:05d}_{source.name}"
                    shutil.move(source, vdir / name)
                    moved.append({"stored": name, "original": str(source)})
                shutil.move(src, dst / "project")
                meta = {
                    "tid": tid, "pid": pid, "title": title, "deleted_at": time.time(),
                    "deleted_at_str": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "video_count": len(moved), "video_locations": moved,
                    "purge_videos": bool(purge_videos),
                    "director": director,
                }
                self._write_json(str(dst / "meta.json"), meta)
            except Exception:
                if (dst / "project").exists() and not src.exists():
                    shutil.move(dst / "project", src)
                for item in reversed(moved):
                    shutil.move(vdir / item["stored"], item["original"])
                vdir.rmdir()
                dst.rmdir()
                raise
            return {"tid": tid, "video_count": len(moved), "title": title}

    def trash_director(self, tid: str, meta: dict | None = None) -> str | None:
        entry = Path(self._trash_entry(tid))
        if meta is None:
            meta = self._read_json(str(entry / "meta.json"), {})
        if not meta.get("pid"):
            return None
        return meta.get("director") or self.project_director(meta["pid"], entry / "project")

    def list_trash(self, director: str | None = None) -> list[dict]:
        root = self._trash_root()
        out = []
        for tid in sorted(os.listdir(root), reverse=True):
            mp = os.path.join(root, tid, "meta.json")
            if os.path.isfile(mp):
                try:
                    with open(mp, encoding="utf-8") as f:
                        meta = json.load(f)
                    if director is None or self.trash_director(tid, meta) == director:
                        out.append(meta)
                except Exception:
                    pass
        return out

    def restore_trash(self, tid: str) -> dict:
        import shutil

        dst = Path(self._trash_entry(tid))
        meta = self._read_json(str(dst / "meta.json"), None)
        if not meta:
            raise RuntimeError("回收站条目不存在：%s" % tid)
        pid = meta["pid"]
        with self._lock(pid):
            proj_src = dst / "project"
            proj_dst = Path(self.root, pid)
            if proj_dst.exists():
                raise RuntimeError("项目 %s 已存在，无法恢复" % pid)
            vdir = dst / "videos"
            locations = meta.get("video_locations")
            if locations is None:
                # Previous versions stored only the basename in the trash.
                config = self._read_json(str(Path(self.root).parent / "config.json"), {})
                out_dir = config.get("output_dir")
                locations = []
                if vdir.is_dir() and out_dir:
                    locations = [{"stored": file.name, "original": str(Path(out_dir, "video", file.name))}
                                 for file in vdir.iterdir() if file.is_file()]
            pairs = [(vdir / item["stored"], Path(item["original"])) for item in locations]
            if vdir.is_dir() and set(vdir.iterdir()) != {source for source, _ in pairs}:
                raise RuntimeError("回收站中仍有未登记的片段")
            for source, target in pairs:
                if source.parent != vdir or not source.is_file() or not target.is_absolute():
                    raise RuntimeError("回收站内的片段记录不完整")
                if target.exists():
                    raise FileExistsError(f"恢复位置已有同名文件：{target}")
            moved = []
            try:
                for source, target in pairs:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(source, target)
                    moved.append((source, target))
                shutil.move(proj_src, proj_dst)
            except Exception:
                for source, target in reversed(moved):
                    shutil.move(target, source)
                raise
            if vdir.exists():
                vdir.rmdir()
            (dst / "meta.json").unlink()
            dst.rmdir()
            return {"pid": pid, "videos_restored": len(moved)}

    def purge_trash(self, tid: str) -> dict:
        """永久删除回收站条目（含视频）。"""
        import shutil
        dst = Path(self._trash_entry(tid))
        metadata = dst / "meta.json"
        meta = self._read_json(str(metadata), {})
        with self._lock(meta.get("pid", tid)):
            if not dst.is_dir():
                raise RuntimeError("回收站条目不存在: %s" % tid)
            video_count = sum(file.is_file() for file in (dst / "videos").glob("*"))
            # Keep the entry visible until Windows has removed its payload.
            for entry in sorted(dst.iterdir(), key=lambda file: file.name != "videos"):
                if entry == metadata:
                    continue
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
            metadata.unlink(missing_ok=True)
            dst.rmdir()
        return {"tid": tid, "purged": True, "video_count": video_count}

    def empty_trash(self, director: str | None = None) -> dict:
        """清空回收站。"""
        purged = videos = 0
        failed = []
        for entry in list(Path(self._trash_root()).iterdir()):
            if not entry.is_dir() or entry.is_symlink():
                continue
            try:
                if director is not None and self.trash_director(entry.name) != director:
                    continue
                result = self.purge_trash(entry.name)
            except (OSError, ValueError, RuntimeError) as error:
                failed.append({"tid": entry.name, "reason": str(error)})
            else:
                purged += 1
                videos += result["video_count"]
        return {"purged": purged, "video_count": videos, "failed": failed}


def shutil_copy(src: str, dst: str):
    import shutil
    shutil.copy2(src, dst)
