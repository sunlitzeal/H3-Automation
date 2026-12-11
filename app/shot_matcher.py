# -*- coding: utf-8 -*-
"""分析结果 → 素材自动关联。

把 analyzer 输出的 need_images（类型+名称）匹配到实际素材文件，
并按槽位排序（场景优先，其次人物，最后道具），生成可视化展示数据。
"""
from __future__ import annotations

import difflib
import os
import re

SHEET_SUFFIXES = ("三视图", "三视", "设定", "settei", "sheet")
TYPE_ORDER = {"场景": 0, "人物": 1, "道具": 2}

# 中文常见停用词（匹配时忽略，避免误命中）
STOP_WORDS = ("的", "了", "在", "是", "和", "与", "及", "夜", "内", "外", "中",
              "上", "下", "里", "处", "家", "个")


def _cjk_tokens(s: str) -> set[str]:
    """提取中文二元组 + 英文单词，用于重合度计算。"""
    toks = set()
    cjk = "".join(ch for ch in s if "\u4e00" <= ch <= "\u9fff")
    for i in range(len(cjk) - 1):
        bg = cjk[i:i + 2]
        if bg not in STOP_WORDS and not any(w in bg for w in STOP_WORDS):
            toks.add(bg)
    for w in re.findall(r"[A-Za-z]{2,}", s):
        toks.add(w.lower())
    return toks


def _overlap_ratio(name: str, astem: str) -> float:
    """中文二元组重合度（0-1）。"""
    a, b = _cjk_tokens(name), _cjk_tokens(astem)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _score(need: dict, asset: dict, global_map: dict) -> float:
    """给「需求 → 素材」打分（0-100）。"""
    name = need["name"]
    aname = asset["name"]
    astem = asset["stem"]

    score = 0.0

    # 1. 全局映射命中
    mapped = global_map.get(name)
    if mapped and (mapped == astem or mapped == aname):
        score += 60

    # 2. 精确匹配
    if aname == name or astem == name:
        score += 50
    # 3. 包含
    elif name in aname or name in astem:
        score += 38
    elif aname in name or astem in name:
        score += 30
    else:
        # 4. 中文二元组重合度（处理「县水利局值班室」vs「水利局防汛值班室」）
        ov = _overlap_ratio(name, astem)
        score += ov * 55
        # 5. 字符序列相似度（兜底）
        ratio = difflib.SequenceMatcher(None, name, astem).ratio()
        score += ratio * 18

    # 6. 类型匹配加成
    ftype = asset.get("folder_type", "其他")
    if ftype == need["type"]:
        score += 20
    elif ftype != "其他":
        score -= 18

    # 7. 人物优先三视图
    if need["type"] == "人物":
        if any(s in astem.lower() for s in SHEET_SUFFIXES):
            score += 15
        elif "_" in astem:
            score -= 5   # 单张立绘不如三视图

    return max(0.0, min(100.0, score))


def match_shot_images(shots: list[dict], assets: list[dict],
                      global_map: dict, min_score: float = 45.0,
                      max_images: int = 9) -> list[dict]:
    """为每个镜头关联素材，返回增强后的镜头列表。"""
    by_name = {a["name"]: a for a in assets}
    by_stem = {a["stem"]: a for a in assets}

    for shot in shots:
        needs = shot.get("need_images") or []
        # 排序：场景→人物→道具，必挂优先
        needs_sorted = sorted(
            needs, key=lambda n: (0 if n.get("required") else 1,
                                  TYPE_ORDER.get(n["type"], 9)))

        bound = []
        used = set()
        slot = 0
        for need in needs_sorted:
            if slot >= max_images:
                break
            # 已在绑定列表里的同名跳过
            key = (need["type"], need["name"])
            if key in used:
                continue
            used.add(key)

            # 候选素材
            cands = []
            for a in assets:
                s = _score(need, a, global_map)
                if s >= min_score:
                    cands.append((s, a))
            cands.sort(key=lambda x: -x[0])

            best = cands[0] if cands else None
            slot += 1
            if best:
                sc, a = best
                bound.append({
                    "slot": slot,
                    "type": need["type"],
                    "name": need["name"],
                    "required": need.get("required", False),
                    "reason": need.get("reason", ""),
                    "file": a["name"],
                    "stem": a["stem"],
                    "path": a["path"],
                    "folder_type": a.get("folder_type", ""),
                    "score": round(sc, 1),
                    "alternatives": [
                        {"file": c[1]["name"], "score": round(c[0], 1)}
                        for c in cands[1:4]
                    ],
                })
            else:
                bound.append({
                    "slot": slot,
                    "type": need["type"],
                    "name": need["name"],
                    "required": need.get("required", False),
                    "reason": need.get("reason", ""),
                    "file": None,
                    "stem": None,
                    "path": None,
                    "score": 0,
                    "alternatives": [],
                })
        shot["bound_images"] = bound
        shot["missing"] = [b["name"] for b in bound if not b["file"]]

    return shots


def summarize(shots: list[dict]) -> dict:
    """统计关联结果。"""
    total = len(shots)
    with_img = sum(1 for s in shots if s.get("bound_images"))
    missing_shots = [s["shot_id"] for s in shots if s.get("missing")]
    all_missing = set()
    for s in shots:
        all_missing.update(s.get("missing") or [])
    return {
        "total_shots": total,
        "shots_with_images": with_img,
        "shots_missing": len(missing_shots),
        "missing_shot_ids": missing_shots[:20],
        "missing_names": sorted(all_missing),
    }
