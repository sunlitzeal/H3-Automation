"""Resolve project-owned output files and publish the current storyboard clips."""
import filecmp
import os
import re
import shutil
import tempfile
from datetime import datetime
from itertools import count
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5


CLIP_NAME = re.compile(r"(\d{2,})(?:_v\d+)?\.mp4")
BATCH_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}[+-]\d{4}_(?:历史整理_)?[a-f0-9]{12}")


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


def same_clip(path, other):
    return (other is not None and path.is_file() and not path.is_symlink()
            and filecmp.cmp(path, other, shallow=False))


def copy_clip(source, destination):
    """Put a complete, verified copy at its destination in one replace."""
    if destination.is_symlink() or (destination.exists() and not destination.is_file()):
        raise ValueError(f"片段路径不是普通文件：{destination}")
    if same_clip(destination, source):
        return
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".pending", delete=False) as temp:
        staging = Path(temp.name)
    try:
        shutil.copyfile(source, staging)
        if not same_clip(staging, source):
            raise OSError(f"片段复制校验失败：{destination.name}")
        os.replace(staging, destination)
    finally:
        staging.unlink(missing_ok=True)


def archive_batch(directory, client=None):
    """Use the time of the first archive, and reuse the same folder through recovery."""
    root = directory / "归档"
    if root.resolve() != root:
        raise ValueError(f"归档目录必须位于片段目录内：{root}")
    root.mkdir(exist_ok=True)
    token = client.replace("-", "")[:12] if re.fullmatch(r"[0-9a-f-]{36}", client or "") else None
    if token:
        existing = [path for path in root.glob(f"*_{token}") if BATCH_NAME.fullmatch(path.name)]
        if existing:
            batch = sorted(existing)[0]
            if batch.resolve() != batch or not batch.is_dir():
                raise ValueError(f"归档批次目录无效：{batch}")
            return batch
    timestamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H-%M-%S%z")
    name = f"{timestamp}_{token}" if token else f"{timestamp}_历史整理_{uuid4().hex[:12]}"
    batch = root / name
    batch.mkdir()
    return batch


def archive_clip(source, batch, name):
    """Keep an existing different file even if a batch encounters the name again."""
    path = batch / name
    for version in count(1):
        candidate = path if version == 1 else batch / f"{path.stem}_v{version}.mp4"
        if candidate.is_symlink():
            continue
        if not candidate.exists() or same_clip(candidate, source):
            copy_clip(source, candidate)
            return candidate.name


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
        checkpoint = state.get("run_checkpoint") or {}
        pending_job = checkpoint.get("pending") or {}
        registered = store.load_json(pid, "clip_exports.json", {})
        directory_media = registered.setdefault(str(folder), {})
        current = {}
        batches = {}

        def keep_previous(path, record, client=None):
            if client not in batches:
                batches[client] = archive_batch(folder, client)
            batch = batches[client]
            name = archive_clip(path, batch, path.name)
            if record:
                registered.setdefault(str(batch), {})[name] = record
                store.save_json(pid, "clip_exports.json", registered)
            store.log(pid, f"归档片段：{folder.name}/归档/{batch.name}/{name}")

        legacy = {}
        tracked = {}
        for label, record in directory_media.items():
            if match := CLIP_NAME.fullmatch(label):
                tracked.setdefault(match[1], []).append(record)
        for path in folder.iterdir():
            match = CLIP_NAME.fullmatch(path.name)
            if match and path.name != f"{match[1]}.mp4" and path.name in directory_media:
                legacy.setdefault(match[1], []).append(path)

        # Only retire exports owned by this project. A surviving group may
        # still be waiting for a rerun, so eligibility depends on the storyboard.
        group_ids = {group["id"] for group in storyboard["groups"]}
        retirement_batch = None
        for name, record in list(directory_media.items()):
            match = CLIP_NAME.fullmatch(name)
            if not match or f"组{match[1]}" in group_ids:
                continue
            path = folder / name
            if not same_clip(path, output_video(output_root, record)):
                continue
            if retirement_batch is None:
                revision = ",".join(sorted(group_ids))
                retirement_batch = str(uuid5(NAMESPACE_URL, f"liucheng:removed:{pid}:{folder}:{revision}"))
            keep_previous(path, record, retirement_batch)
            path.unlink()
            del directory_media[name]
            store.save_json(pid, "clip_exports.json", registered)

        for group in storyboard["groups"]:
            bid = group["id"]
            if not re.fullmatch(r"组\d{2,}", bid):
                continue
            block = blocks.get(bid) or {}
            if pending_job.get("block") == bid or block.get("status") != "done":
                continue
            final = block.get("final") or {}
            source = output_video(output_root, final)
            if source is None:
                continue
            number = bid[1:]
            name = f"{number}.mp4"
            destination = folder / name
            if destination.is_symlink() or (destination.exists() and not destination.is_file()):
                raise ValueError(f"当前片段路径不是普通文件：{destination}")
            if destination.is_file() and not same_clip(destination, source):
                record = next((item for item in tracked.get(number, ())
                               if same_clip(destination, output_video(output_root, item))), None)
                keep_previous(destination, record, block.get("clip_batch_id") or checkpoint.get("client_id"))
            copy_clip(source, destination)
            current[name] = final
            if directory_media.get(name) != final:
                directory_media[name] = final
                store.save_json(pid, "clip_exports.json", registered)
                store.log(pid, f"块 {bid} 已同步片段：{folder.name}/{name}")
            for prior in legacy.get(number, ()):
                record = directory_media[prior.name]
                if not same_clip(prior, output_video(output_root, record)):
                    continue
                if not same_clip(prior, source):
                    keep_previous(prior, record)
                prior.unlink()
                del directory_media[prior.name]
                store.save_json(pid, "clip_exports.json", registered)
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
        archived_batch = (skill_folder is not None and folder.parent == skill_folder / "归档"
                          and BATCH_NAME.fullmatch(folder.name))
        if (not folder.is_absolute() or folder.resolve() != folder
                or not (legacy_folder or folder == skill_folder or archived_batch)):
            continue
        for name, record in media.items():
            path = folder / name
            if not re.fullmatch(r"\d{2,}(?:_v\d+)?\.mp4", name) or not path.is_file() or path.is_symlink():
                continue
            source = output_video(output_root, record)
            if legacy_folder or (source and filecmp.cmp(source, path, shallow=False)):
                yield path
