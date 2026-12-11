# -*- coding: utf-8 -*-
"""final_v3 组结构 → 导演台 timeline（提示词原文透传，图槽按分镜清单）。"""
import json


def snap(seconds, fps=24):
    base = max(5, int(round(seconds * fps)))
    return base + (5 - (base % 17)) % 17


# ── 实测统计（组03A 同一提示词，多轮）：
#    107帧(4.5s): 3/3 静音   124帧(5.2s): 0/1   141帧(5.9s): 1/1   175帧(7.3s): 0/3
#    → 保守取 107 帧（唯一 100% 静音样本），配合 QC 重跑兜底 ──
MAX_FRAMES_PER_SEGMENT = 107


def split_frames(total: int, max_frames: int = MAX_FRAMES_PER_SEGMENT) -> list[int]:
    """把总帧数拆成若干个 ≤max_frames 的合法 H3 帧数（17k+5 网格）。

    例：175 → [90, 90]；226 → [141, 90]；107 → [107]
    """
    if total <= max_frames:
        return [total]
    n = -(-total // max_frames)  # ceil
    per = total // n
    parts = []
    remaining = total
    for i in range(n):
        if i == n - 1:
            frames = remaining
        else:
            frames = per
            remaining -= frames
        # 对齐到 17k+5 网格
        frames = snap(frames / 24.0, 24)
        if frames > max_frames:
            frames = snap((max_frames) / 24.0, 24)
        parts.append(frames)
        remaining = total - sum(parts)
    # 修正累计误差：最后一段吸收
    diff = total - sum(parts)
    if diff != 0:
        parts[-1] = snap((parts[-1] + diff) / 24.0, 24)
    return parts


def build_timeline_final(group: dict, match_result: dict,
                         settings: dict, task_type_label: str):
    """group = parser_final 的组结构；match_result = {slots: {slot: filename}}。"""
    fps = int(settings.get("fps", 24))
    width = int(settings.get("width", 864))
    height = int(settings.get("height", 480))
    ref_max = max(width, height)

    slots = {int(k): v for k, v in (match_result.get("slots") or {}).items()}
    # 槽位号 → 图片文件名（按分镜表挂图清单映射）
    slot_files = {}
    for img in group.get("images", []):
        slot = img["slot"]
        name = img["name"]
        fn = slots.get(slot)
        if fn:
            slot_files[slot] = fn

    prompt = group["prompt"]  # 原文透传，不转换
    exact_frames = group.get("frame_count")
    frames = exact_frames if exact_frames is not None else snap(group["seconds"], fps)
    continuity = bool(group.get("continuity")) and exact_frames is None

    refs = [{"index": slot - 1, "imageFile": fn, "fileName": "",
             "type": "input", "subfolder": ""}
            for slot, fn in sorted(slot_files.items())]

    # ── 自动拆分：超过 141 帧的组按帧数均分（实测 >141帧 人声率 100%）──
    frame_parts = [frames] if exact_frames is not None else split_frames(frames, MAX_FRAMES_PER_SEGMENT)

    segs = []
    start = 0
    for pi, pf in enumerate(frame_parts):
        seg_prompt = prompt
        # 多段拆分时，仅第一段保留完整提示词，后续段沿用（导演台 continuity 处理）
        seg = {
            "id": "seg_%s_%d" % (group["id"], pi),
            "start": start,
            "length": pf,
            "frameCount": pf,
            "durationSec": pf / fps if exact_frames is not None else int(round(pf / fps)),
            "prompt": seg_prompt,
            "negativePrompt": "",
            "taskType": "",
            "refs": [dict(r) for r in refs],
            "refAudios": [],
            "refVideos": [],
            "genImage": {"imageFile": ""},
            "startImage": None,
            "endImage": None,
            "continuityFromPrev": continuity if pi == 0 else True,
            "refImageSize": "match",
            "loras": [],
        }
        segs.append(seg)
        start += pf

    total = sum(frame_parts)
    timeline = {
        "version": 5,
        "editMode": "segment",
        "totalFrames": total,
        "frameRate": fps,
        "video": {"fileName": "", "videoFile": "", "subfolder": "",
                  "type": "input", "frames": [], "frameMap": [],
                  "sourceFrameCount": total, "deletedSourceRanges": []},
        "videoClips": [],
        "global": {
            "taskType": task_type_label,
            "prompt": "", "refs": [], "refAudios": [],
            "referenceVideo": {"videoFile": "", "fileName": "",
                               "type": "input", "subfolder": ""},
            "continuousReference": False,
            "commonEnabled": False, "commonCollapsed": False,
            "refVideos": [], "genImage": {"imageFile": ""},
        },
        "output": {
            "mode": "fixed",
            "aspectRatio": settings.get("aspect_ratio", "16:9 (宽屏)"),
            "megapixels": round(width * height / 1e6, 2),
            "multiple": 32, "longEdge": max(width, height),
            "width": width, "height": height,
            "maxExportFrames": 0, "exportMode": "all",
            "audioMode": settings.get("audio_mode", "generate"),
            "exportSourceImages": False,
            "exportPreFaceRefine": True,
            "refImageSize": "match",
            "continuityEnabled": True,
            "continuityOverlapFrames": int(settings.get("continuity_overlap_frames", 22)),
            "continuityMode": settings.get("continuity_mode", "guide"),
            "continuityRedraw": 0.65,
            "continuityKeepTail": True,
        },
        "runSelectEnabled": False,
        "runSelection": [],
        "segments": segs,
        "timelineMode": "prompt_batch",
        "width": width, "height": height, "refMaxSize": ref_max,
        "gen": {"defaultFrameCount": 124},
    }
    meta = {"group_id": group["id"], "total_frames": total,
            "fps": fps, "refs": [r["imageFile"] for r in refs]}
    return timeline, meta
