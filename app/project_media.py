"""Resolve project-owned output files and publish the current storyboard clips."""
import filecmp
import os
import re
import shutil
import tempfile
from pathlib import Path


def output_video(root, record):
    filename = record.get("filename", "")
    if (not root or not filename or record.get("type") not in (None, "output")
            or Path(filename).name != filename or Path(filename).suffix.lower() != ".mp4"):
        return None
    root = Path(root).resolve()
    candidate = (root / record.get("subfolder", "") / filename).resolve()
    return candidate if candidate.is_relative_to(root) and candidate.is_file() else None


def legacy_clip_folder(binding, pid):
    selected = binding.get("asset_main_dir")
    if not selected or not re.fullmatch(r"\d{8}_\d{6}_[a-f0-9]{6}", pid):
        return None
    selected = Path(selected)
    if not selected.is_absolute() or not selected.is_dir():
        return None
    project = (selected.parent if selected.name == "素材" else selected).resolve()
    parent = project / "片段"
    folder = parent / ("当前-" + pid)
    if parent.resolve().parent != project or folder.resolve().parent != parent.resolve():
        raise ValueError("片段目录必须位于当前项目内")
    return folder


def skill_video_folder(binding, storyboard, kind):
    """Find the already-created video folder next to the bound 素材 directory."""
    selected = binding.get("asset_main_dir")
    if not selected:
        return None
    selected = Path(selected)
    if not selected.is_absolute() or not selected.is_dir():
        return None
    project = (selected.parent if selected.name == "素材" else selected).resolve()
    for raw in (Path(storyboard.get("source") or "").stem, storyboard.get("title") or ""):
        title = raw.removesuffix("_分镜").strip().strip("《》").strip()
        if not title or title in (".", "..") or re.search(r'[<>:"/\\|?*]', title):
            continue
        folder = project / f"{title}_{kind}"
        if folder.is_dir() and folder.resolve() == folder:
            return folder
    return None


def skill_clip_folder(binding, storyboard):
    return skill_video_folder(binding, storyboard, "片段")


def stitched_video(output_root, record, final_folder):
    """Resolve a history item only in the project's 成品 folder or prior output root."""
    filename = record.get("filename", "")
    if not filename or Path(filename).name != filename or Path(filename).suffix.lower() != ".mp4":
        return None
    if final_folder and record.get("path"):
        path = Path(record["path"])
        expected = final_folder / filename
        if path == expected and path.resolve() == expected and path.is_file():
            return path
    return output_video(output_root, {"filename": filename})


def publish_clip(source, directory, number):
    """Reuse the same content; reserve a versioned name for a different clip."""
    for version in range(1, 10000):
        name = f"{number}.mp4" if version == 1 else f"{number}_v{version}.mp4"
        destination = directory / name
        if destination.is_symlink():
            continue
        if destination.exists():
            if destination.is_file() and filecmp.cmp(source, destination, shallow=False):
                return name
            continue
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".pending", delete=False) as temp:
            temporary_clip = Path(temp.name)
        try:
            shutil.copyfile(source, temporary_clip)
            try:
                if os.name == "nt":
                    temporary_clip.rename(destination)
                else:
                    os.link(temporary_clip, destination)
            except FileExistsError:
                continue
            return name
        finally:
            temporary_clip.unlink(missing_ok=True)
    raise FileExistsError(f"片段 {number} 的版本号已用完")


def sync_current_clips(store, pid, output_root):
    with store._lock(pid):
        storyboard = store.load_json(pid, "storyboard.json") or {}
        if storyboard.get("format") != "h3_markdown":
            return None
        folder = skill_clip_folder(store.load_json(pid, "asset_directory.json") or {}, storyboard)
        if folder is None:
            return None
        state = store.get_state(pid, strict=True)
        blocks = state.get("blocks") or {}
        pending_job = (state.get("run_checkpoint") or {}).get("pending") or {}
        registered = store.load_json(pid, "clip_exports.json", {})
        directory_media = registered.setdefault(str(folder), {})
        current = {}
        for group in storyboard["groups"]:
            bid = group["id"]
            if not re.fullmatch(r"组\d{2,}", bid):
                continue
            block = blocks.get(bid) or {}
            if pending_job.get("block") == bid or block.get("status") in ("running", "sampling"):
                continue
            final = block.get("final") or {}
            source = output_video(output_root, final)
            if source is None:
                continue
            name = publish_clip(source, folder, bid[1:])
            current[name] = final
            if directory_media.get(name) != final:
                directory_media[name] = final
                store.save_json(pid, "clip_exports.json", registered)
                store.log(pid, f"块 {bid} 已同步片段：{folder.name}/{name}")
        return folder, current


def _media_blocks(state):
    yield from (state.get("blocks") or {}).values()
    for change in state.get("previous_block_results") or ():
        yield from (change.get("blocks") or {}).values()
    yield from state.get("previous_media") or ()


def project_videos(store, project_dir, output_root, pid):
    """Yield only documented outputs or verified copies belonging to the project."""
    def read(name, default):
        return store._read_json(str(project_dir / name), default)

    binding = read("asset_directory.json", {})
    legacy = legacy_clip_folder(binding, pid)
    storyboard = read("storyboard.json", {})
    skill_folder = skill_clip_folder(binding, storyboard)
    final_folder = skill_video_folder(binding, storyboard, "成品")
    for block in _media_blocks(read("state.json", {})):
        final = output_video(output_root, block.get("final") or {})
        for item in [block.get("final") or {}, *(block.get("outputs") or [])]:
            if path := output_video(output_root, item):
                yield path
        archive = block.get("archive") or {}
        name = archive.get("filename", "")
        if final and re.fullmatch(r"\d{2,}(?:_v\d+)?\.mp4", name):
            directory = Path(archive["directory"]) if archive.get("directory") else legacy.parent if legacy else None
            if directory is None:
                continue
            if archive.get("directory") and (
                    directory.name != "归档-" + pid or directory.parent.name != "片段"
                    or not directory.is_absolute() or directory.resolve() != directory):
                continue
            copy = directory / name
            if copy.is_file() and not copy.is_symlink() and filecmp.cmp(final, copy, shallow=False):
                yield copy

    for item in read("stitch_history.json", []):
        # Old same-title exports could overwrite each other.
        if f"_{pid}_" in item.get("filename", "") and (path := stitched_video(output_root, item, final_folder)):
            yield path

    for directory, media in read("clip_exports.json", {}).items():
        folder = Path(directory)
        legacy_folder = folder.name == "当前-" + pid and folder.parent.name == "片段"
        if (not folder.is_absolute() or folder.resolve() != folder
                or not (legacy_folder or folder == skill_folder)):
            continue
        for name, record in media.items():
            path = folder / name
            if not re.fullmatch(r"\d{2,}(?:_v\d+)?\.mp4", name) or not path.is_file() or path.is_symlink():
                continue
            source = output_video(output_root, record)
            if legacy_folder or (source and filecmp.cmp(source, path, shallow=False)):
                yield path
