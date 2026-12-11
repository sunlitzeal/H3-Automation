# -*- coding: utf-8 -*-
"""工作流构建：UI 工作流 → ComfyUI API 图，填入剧本 segments。

流程：
  1. ui_to_api(): 模板工作流（浏览器保存的 UI 格式）→ API 提交格式，
     依据 /object_info 的输入顺序把 widgets_values 逐槽对位。
  2. build_timeline(): 分镜块 → 导演台 timeline_data JSON（segments/refs/秒数）。
  3. build_graph(): 转换模板 + 参数化导演台节点（timeline/分辨率/seed）。
"""
from __future__ import annotations

import copy
import json
import re

WIDGET_SCALARS = {"INT", "FLOAT", "STRING", "BOOLEAN", "BDGROUP", "COMBO"}
# 前端-only 节点：不进 API 图
FRONTEND_ONLY = {"MarkdownNote", "Note"}


# ────────────────────────── UI → API 转换 ──────────────────────────

def _is_widget_entry(entry) -> bool:
    """object_info 输入项是否为 widget（可从 widgets_values / named 取值）。"""
    if not entry:
        return False
    typ = entry[0]
    if isinstance(typ, list):        # 旧式 COMBO：直接是选项列表
        return True
    if isinstance(typ, str):
        if typ in WIDGET_SCALARS:    # INT/FLOAT/STRING/BOOLEAN/BDGROUP/COMBO
            return True
        if typ.startswith("COMFY_"):  # 新式动态组合框（COMFY_DYNAMICCOMBO_V3 等）
            return True
    return False


def _is_dynamic_combo(entry) -> bool:
    typ = entry[0] if entry else None
    return isinstance(typ, str) and typ.startswith("COMFY_") and typ != "COMBO"


def _entry_options(entry) -> dict:
    if isinstance(entry, (list, tuple)) and len(entry) > 1 and isinstance(entry[1], dict):
        return entry[1]
    return {}


def ui_to_api(ui: dict, object_info: dict) -> dict:
    """UI 工作流 JSON → API prompt 格式。

    ui: {"nodes": [{"id","type","mode","inputs":[{name,link}],"widgets_values":[],...}],
         "links": [[link_id, from_id, from_slot, to_id, to_slot, type], ...]}
    object_info: {class_type: {"input": {"required": {...}, "optional": {...}}}}
    """
    links = {l[0]: l for l in ui.get("links", [])}
    api: dict[str, dict] = {}
    warnings = []

    for node in ui.get("nodes", []):
        nid = str(node["id"])
        ct = node["type"]
        mode = int(node.get("mode", 0) or 0)
        if mode in (2, 4) or ct in FRONTEND_ONLY:  # muted/bypassed/纯前端节点
            continue
        spec = object_info.get(ct)
        if spec is None:
            raise KeyError("ComfyUI 未提供节点 %s 的 object_info（未安装该自定义节点？）" % ct)
        api[nid] = {"class_type": ct, "inputs": {}}

    for node in ui.get("nodes", []):
        nid = str(node["id"])
        if nid not in api:
            continue
        ct = node["type"]
        spec = object_info[ct]["input"]
        required = spec.get("required", {}) or {}
        optional = spec.get("optional", {}) or {}
        ordered = list(required.items()) + list(optional.items())

        link_by_name = {}
        for inp in node.get("inputs", []) or []:
            if inp.get("name") and inp.get("link") is not None:
                link_by_name[inp["name"]] = inp["link"]

        widgets = node.get("widgets_values", []) or []
        named = node.get("widgets_values_named") or {}
        required_names = set(required.keys())
        ordered_names = {n for n, _ in ordered}
        # UI-only 槽位：named 里有、object_info 里没有（DOM 控件 / 子控件 / seed 控件）
        ui_only = [k for k in named
                   if k not in ordered_names and k != "control_after_generate"]
        wi = 0
        consumed = 0      # 真实 widget 输入消耗（named + positional + 主动省略）
        control_extra = 0  # seed 后面的控件模式串槽位
        for name, entry in ordered:
            opts = _entry_options(entry)
            if name in link_by_name:
                lk = links[link_by_name[name]]
                api[nid]["inputs"][name] = [str(lk[1]), int(lk[2])]
                continue
            if not _is_widget_entry(entry):
                # 纯接线口未连接 → 省略
                continue
            is_required = name in required_names
            if name in named and not isinstance(named.get(name), dict):
                nv = named[name]
                if _is_dynamic_combo(entry):
                    if is_required:
                        # 必填动态组合框：字符串即选项（如 format="auto"）
                        api[nid]["inputs"][name] = nv
                        consumed += 1
                    else:
                        # 可选动态组合框：省略，让后端走默认（传裸字符串会崩 execute）
                        consumed += 1
                else:
                    api[nid]["inputs"][name] = nv
                    consumed += 1
                if opts.get("control_after_generate"):
                    control_extra += 1
                continue
            if _is_dynamic_combo(entry) and not is_required:
                consumed += 1  # 省略 optional 动态组合框
                continue
            if wi < len(widgets):
                api[nid]["inputs"][name] = widgets[wi]
            wi += 1
            consumed += 1
            if opts.get("control_after_generate"):
                control_extra += 1
                if wi < len(widgets):
                    wi += 1  # 丢弃 seed 后面的 "fixed/randomize" 控件串
        accounted = consumed + control_extra + len(ui_only)
        if accounted != len(widgets):
            warnings.append("节点 %s(%s)：对账 %d/%d 个 widget 槽位"
                            "（实耗 %d + 控件 %d + UI-only %d；差额通常是已接线输入的 UI 残留值，可忽略）"
                            % (nid, ct, accounted, len(widgets), consumed,
                               control_extra, len(ui_only)))
    return api, warnings


# ────────────────────────── 帧数换算 ──────────────────────────

def snap_frames(seconds: float, fps: int = 24) -> int:
    """秒 → H3 合法帧数（17k+5 网格）。"""
    base = max(5, int(round(seconds * fps)))
    base += (5 - (base % 17)) % 17
    return base


# ────────────────────────── 提示词组装 ──────────────────────────

RE_NEG_LINE = re.compile(r"负面提示词\s*[：:].*?(?=\s*【分镜】|\s*△|$)", re.S)
RE_META_TAIL = re.compile(r"（\s*视频结尾\s*）\s*→?\s*衔接至视频\s*\d+\s*$")


def compose_segment_prompts(block: dict, settings: dict) -> list[str]:
    """一个分镜块的原始文本 → 每镜头一段提示词。

    seg0 = 块头（人物/场景/道具）+ 分镜 + 镜头1；segN = 镜头N 原文。
    strip_negative：删除负面提示词行（H3 无负向分支，写在正向里只会起反作用）。
    """
    strip_neg = settings.get("strip_negative", True)
    strip_meta = settings.get("strip_meta", True)
    raw = block.get("raw_text", "")

    m = re.search(r"【分镜】", raw)
    if m:
        pre = raw[: m.end()]
        shots_raw = re.split(r"△", raw[m.end():])
    else:
        pre = ""
        shots_raw = re.split(r"△", raw)

    if strip_neg:
        pre = RE_NEG_LINE.sub("", pre)
    parts = []
    for s in shots_raw:
        s = s.strip()
        if not s:
            continue
        if strip_meta:
            s = RE_META_TAIL.sub("", s).rstrip()
        parts.append(s)

    if not parts:
        # 无 △ 结构：逐镜头用解析出的 text
        parts = [sh.get("text", "") for sh in block.get("shots", []) if sh.get("text")]
        pre = ""

    prompts = []
    if m:
        first = (pre.rstrip() + "\n" + parts[0]).strip() if parts else pre.strip()
        prompts = [first] + parts[1:]
    else:
        prompts = parts
    return [p for p in prompts if p.strip()]


# ────────────────────────── timeline 构建 ──────────────────────────

def _empty_ref_obj():
    return {"imageFile": "", "fileName": "", "type": "input", "subfolder": ""}


def build_timeline(block: dict, match_result: dict, settings: dict,
                    task_type_label: str) -> tuple[dict, dict]:
    """分镜块 → (timeline_data JSON, meta)。

    返回的 meta 含 segments 的帧区间信息，供运行器记录。
    """
    fps = int(settings.get("fps", 24))
    width = int(settings.get("width", 1280))
    height = int(settings.get("height", 736))
    ref_max = int(settings.get("ref_max_size") or max(width, height))
    overlap = int(settings.get("continuity_overlap_frames", 22))
    continuity = bool(settings.get("continuity_from_prev", True))
    max_ref = int(settings.get("max_ref_images", 9))

    slots = {int(k): v for k, v in (match_result.get("slots") or {}).items()}
    prompts = compose_segment_prompts(block, settings)
    shots = block.get("shots", [])
    n = max(len(prompts), len(shots))
    if n == 0:
        raise ValueError("分镜块 %s 没有任何镜头" % block.get("id"))

    seg_list = []
    meta_segs = []
    start = 0
    for i in range(n):
        sec = shots[i]["seconds"] if i < len(shots) else 5.0
        frames = snap_frames(float(sec or 5.0), fps)
        prompt = prompts[i] if i < len(prompts) else prompts[-1]
        # 参考图挂到每一段：只挂第一段会让后续镜头退化成文生视频（H3 r2v 无参考即 t2v）
        refs = []
        for s in sorted(slots):
            if s > max_ref:
                continue
            refs.append({
                "index": s - 1,
                "imageFile": slots[s],
                "fileName": "",
                "type": "input",
                "subfolder": "",
            })
        seg = {
            "id": "seg_%s_%d" % (block.get("id", "b"), i + 1),
            "start": start,
            "length": frames,
            "frameCount": frames,
            "durationSec": int(round(frames / fps)),
            "prompt": prompt,
            "negativePrompt": "",
            "taskType": "",
            "refs": refs,
            "refAudios": [],
            "refVideos": [],
            "genImage": {"imageFile": ""},
            "startImage": None,
            "endImage": None,
            "continuityFromPrev": bool(continuity) if i > 0 else False,
            "refImageSize": "match",
            "loras": [],
        }
        seg_list.append(seg)
        meta_segs.append({"index": i, "start": start, "frames": frames,
                          "seconds": round(frames / fps, 2),
                          "refs": [r["imageFile"] for r in refs]})
        start += frames
    total = start

    timeline = {
        "version": 5,
        "editMode": "segment",
        "totalFrames": total,
        "frameRate": fps,
        "video": {
            "fileName": "", "videoFile": "", "subfolder": "",
            "type": "input", "frames": [], "frameMap": [],
            "sourceFrameCount": total, "deletedSourceRanges": [],
        },
        "videoClips": [],
        "global": {
            "taskType": task_type_label,
            "prompt": settings.get("global_prompt", "") or "",
            "refs": [],
            "refAudios": [],
            "referenceVideo": _empty_ref_obj(),
            "continuousReference": False,
            "commonEnabled": False,
            "commonCollapsed": False,
            "refVideos": [],
            "genImage": {"imageFile": ""},
        },
        "output": {
            "mode": "fixed",
            "aspectRatio": settings.get("aspect_ratio", "16:9 (宽屏)"),
            "megapixels": round(width * height / 1e6, 2),
            "multiple": 32,
            "longEdge": max(width, height),
            "width": width,
            "height": height,
            "maxExportFrames": 0,
            "exportMode": "all",
            "audioMode": settings.get("audio_mode", "generate"),
            "exportSourceImages": False,
            "exportPreFaceRefine": bool(settings.get("export_pre_face_refine", True)),
            "refImageSize": "match",
            "continuityEnabled": True,
            "continuityOverlapFrames": overlap,
            "continuityMode": settings.get("continuity_mode", "guide"),
            "continuityRedraw": float(settings.get("continuity_redraw", 0.65)),
            "continuityKeepTail": True,
        },
        "runSelectEnabled": False,
        "runSelection": [],
        "segments": seg_list,
        "timelineMode": "prompt_batch",
        "width": width,
        "height": height,
        "refMaxSize": ref_max,
        "gen": {"defaultFrameCount": 124},
    }
    meta = {"block_id": block.get("id"), "total_frames": total,
            "fps": fps, "segments": meta_segs}
    return timeline, meta


# ────────────────────────── 导演台图参数化 ──────────────────────────

DIRECTOR_CLASS = "MiniMaxH3Director"


def find_director_node(api_graph: dict) -> str:
    cands = [nid for nid, n in api_graph.items()
             if n["class_type"] == DIRECTOR_CLASS]
    if len(cands) != 1:
        raise KeyError("模板里应恰好有 1 个 %s 节点，找到 %d 个" %
                       (DIRECTOR_CLASS, len(cands)))
    return cands[0]


def build_graph(api_template: dict, timeline: dict, settings: dict) -> dict:
    """在 API 模板上参数化导演台节点，返回可提交图。"""
    graph = copy.deepcopy(api_template)
    nid = find_director_node(graph)
    inputs = graph[nid]["inputs"]
    out = timeline["output"]

    inputs["timeline_data"] = json.dumps(timeline, ensure_ascii=False)
    inputs["total_frames"] = timeline["totalFrames"]
    inputs["width"] = out["width"]
    inputs["height"] = out["height"]
    inputs["ref_max_size"] = timeline["refMaxSize"]
    inputs["frame_rate"] = float(timeline["frameRate"])
    if "seed" in inputs:
        inputs["seed"] = int(settings.get("seed", 666))
    if "global_prompt" in inputs:
        inputs["global_prompt"] = settings.get("global_prompt", "") or ""
    return graph
