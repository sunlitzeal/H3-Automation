# -*- coding: utf-8 -*-
"""素材自动匹配器：剧本实体（人物/场景/道具）→ ComfyUI 参考图。

素材库约定：按类型分文件夹（人物/场景/道具），文件名含名称，
人物优先取「名称三视图」。

匹配优先级：
  1. 项目内手动指定（overrides）
  2. assets_map.json 全局映射
  3. 人物：名称+「三视图」 > 完全同名 > 包含名称 > 模糊相似
  4. 场景/道具：完全同名 > 包含名称 > 模糊相似
类型文件夹加成/惩罚：实体类型与素材所在文件夹类型一致加分，错配减分。

每个 <Picture N> 标签对应一个槽位；同槽多个实体取最高分文件。
匹配结果写入项目 matches.json，控制台可逐个手动改配。
"""
from __future__ import annotations

import difflib
import filecmp
import hashlib
import tempfile
import itertools
import os
import re
import shutil

IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
TYPE_KEYWORDS = {
    "人物": ("人物", "角色", "char", "role"),
    "场景": ("场景", "scene", "bg", "背景"),
    "道具": ("道具", "prop", "物品"),
}
SHEET_SUFFIXES = ("三视图", "三视", "设定", "settei", "sheet")


def infer_folder_type(folder_name: str) -> str:
    low = folder_name.lower()
    for typ, keys in TYPE_KEYWORDS.items():
        if any(k in low for k in keys):
            return typ
    return "其他"


def scan_assets(roots: list[str]) -> list[dict]:
    """扫描素材根目录，返回 [{name, stem, ext, path, rel, folder_type}]。"""
    out = []
    seen = set()
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            rel_dir = os.path.relpath(dirpath, root)
            ftype = infer_folder_type(os.path.basename(dirpath))
            root_name = os.path.basename(os.path.normpath(root))
            if root_name in TYPE_KEYWORDS:
                ftype = root_name
            elif rel_dir == ".":
                ftype = "其他"
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in IMG_EXTS:
                    continue
                key = (fn, os.path.getsize(os.path.join(dirpath, fn)))
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "name": fn,
                    "stem": os.path.splitext(fn)[0],
                    "ext": ext,
                    "path": os.path.join(dirpath, fn),
                    "folder_type": ftype,
                })
    return out


def _norm_name(name: str) -> str:
    n = name.strip()
    n = re.sub(r"^(县|市|省)", "", n)
    n = re.sub(r"(场景|的|图|照片|参考图)$", "", n)
    return n or name.strip()


def _name_variants(name: str) -> list[str]:
    base = name.strip()
    variants = [base]
    stripped = _norm_name(base)
    if stripped and stripped != base:
        variants.append(stripped)
    return variants


def _is_sheet(stem: str, name: str) -> bool:
    return stem.startswith(name) and any(
        s in stem[len(name):] for s in SHEET_SUFFIXES
    )


def score_entity(entity_name: str, entity_type: str, asset: dict) -> float:
    stem = asset["stem"]
    best = 0.0
    for name in _name_variants(entity_name):
        if stem == name:
            s = 100.0
            if entity_type == "人物" and asset["name"].lower().endswith(".jpg"):
                s += 1  # 同分优先 jpg（体积小）
            best = max(best, s)
        elif _is_sheet(stem, name):
            # 人物三视图最优；场景/道具的三视图图同样加分但略低
            best = max(best, 110.0 if entity_type == "人物" else 96.0)
        elif name in stem:
            s = 90.0 + max(0.0, (12 - len(stem))) * 0.5
            best = max(best, s)
        elif stem in name:
            best = max(best, 85.0)
        else:
            ratio = difflib.SequenceMatcher(None, name, stem).ratio()
            if ratio >= 0.55:
                best = max(best, ratio * 80.0)
    # 文件夹类型一致性
    ftype = asset["folder_type"]
    if ftype != "其他":
        if ftype == entity_type:
            best += 8.0
        else:
            best -= 15.0
    return best


def load_global_map(path: str) -> dict:
    if os.path.isfile(path):
        import json
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()
                        if isinstance(v, str)}
        except Exception:
            pass
    return {}


class AssetMatcher:
    def __init__(self, config: dict, project_dir: str | None = None):
        self.config = config
        self.assets = scan_assets(config.get("asset_roots", []))
        self.global_map = load_global_map(
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         config.get("assets_map", "assets_map.json"))
        )
        self.overrides: dict[str, str] = {}
        if project_dir:
            mp = os.path.join(project_dir, "matches.json")
            if os.path.isfile(mp):
                import json
                with open(mp, encoding="utf-8") as f:
                    data = json.load(f)
                self.overrides = {
                    str(k): str(v) for k, v in
                    (data.get("overrides") or {}).items() if isinstance(v, str)
                }
        self.min_score = float(
            config.get("defaults", {}).get("min_match_score", 55)
        )
        self.input_dir = config.get("comfyui_input_dir", "")

    # ── 单实体 ──
    def match_one(self, name: str, entity_type: str) -> dict:
        if not name:
            return {"file": None, "score": 0, "matched": False,
                    "source": "empty", "alternatives": []}
        # 手动指定 / 全局映射
        for src, mapping in (("override", self.overrides),
                             ("map", self.global_map)):
            if name in mapping:
                want = mapping[name]
                stem = os.path.splitext(want)[0]
                hit = next((a for a in self.assets
                            if a["name"] == want or a["stem"] == stem), None)
                if hit:
                    return {"file": hit["name"], "score": 1000, "matched": True,
                            "source": src, "alternatives": []}
        scored = sorted(
            ((score_entity(name, entity_type, a), a) for a in self.assets),
            key=lambda x: -x[0],
        )
        best_score, best = scored[0] if scored else (0.0, None)
        alts = [
            {"file": a["name"], "score": round(s, 1)}
            for s, a in scored[:6] if s >= self.min_score
        ]
        ok = best is not None and best_score >= self.min_score
        return {
            "file": best["name"] if ok else None,
            "score": round(best_score, 1),
            "matched": ok,
            "source": "auto",
            "alternatives": alts,
        }

    # ── 整块 ──
    def match_block(self, block: dict) -> dict:
        """返回 {slots: {tag: file}, entities: [...], unmatched: [...]}。"""
        entities = []  # [{kind, name, tag, ...match}]
        for c in block.get("characters", []):
            m = self.match_one(c["name"], "人物")
            m.update({"kind": "人物", "name": c["name"], "tag": c.get("tag")})
            entities.append(m)
        sc = block.get("scene") or {}
        if sc.get("name"):
            m = self.match_one(sc["name"], "场景")
            m.update({"kind": "场景", "name": sc["name"], "tag": sc.get("tag")})
            entities.append(m)
        for p in block.get("props", []):
            m = self.match_one(p["name"], "道具")
            m.update({"kind": "道具", "name": p["name"], "tag": p.get("tag")})
            entities.append(m)

        # 槽位解析：同槽多实体取最高分
        slots: dict[int, dict] = {}
        for e in entities:
            if not e["tag"] or not e["matched"]:
                continue
            cur = slots.get(e["tag"])
            if cur is None or e["score"] > cur["score"]:
                slots[e["tag"]] = e
        slot_files: dict[int, str] = {}
        for tag, e in slots.items():
            slot_files[tag] = e["file"]

        # 未打标签的实体 → 自动补下一个空槽
        auto_tag = self.config.get("defaults", {}).get("auto_tag", True)
        max_ref = int(self.config.get("defaults", {}).get("max_ref_images", 9))
        used = set(slot_files.keys())
        file_to_tag = {v: k for k, v in slot_files.items()}
        if auto_tag:
            for e in entities:
                if e["tag"] or not e["matched"]:
                    continue
                f = e["file"]
                if f in file_to_tag:      # 同图复用已有槽
                    e["tag"] = file_to_tag[f]
                    continue
                nxt = next((t for t in range(1, max_ref + 1) if t not in used), None)
                if nxt is None:
                    e["_note"] = "参考图槽位已满（最多 %d 张）" % max_ref
                    continue
                e["tag"] = nxt
                used.add(nxt)
                file_to_tag[f] = nxt
                slot_files[nxt] = f
                slots[nxt] = e

        unmatched = [e["name"] for e in entities if not e["matched"]]
        return {
            "slots": {str(k): v for k, v in slot_files.items()},
            "entities": entities,
            "unmatched": unmatched,
        }

    # ── 落盘到 input 根 ──
    def ensure_in_input_root(self, filename: str) -> str:
        """确保文件存在于 ComfyUI input 根目录，返回引用名。"""
        if not filename:
            return filename
        src = next((a["path"] for a in self.assets if a["name"] == filename), None)
        if self.config.get("project_assets"):
            if not src:
                raise FileNotFoundError("本剧本素材目录中找不到：" + filename)
            # The shared ComfyUI input directory may receive concurrent projects.
            with open(src, "rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            name = digest + os.path.splitext(filename)[1]
            destination = os.path.join(self.input_dir, name)
            if not os.path.isfile(destination):
                with tempfile.NamedTemporaryFile(dir=self.input_dir, delete=False) as tmp:
                    pending = tmp.name
                try:
                    shutil.copyfile(src, pending)
                    os.replace(pending, destination)
                finally:
                    if os.path.exists(pending):
                        os.remove(pending)
            return name
        dst = os.path.join(self.input_dir, filename)
        if os.path.isfile(dst):
            if src and not filecmp.cmp(dst, src, shallow=False):
                stem, ext = os.path.splitext(filename)
                for i in itertools.count(2):
                    alt = "%s_%d%s" % (stem, i, ext)
                    altp = os.path.join(self.input_dir, alt)
                    if not os.path.isfile(altp):
                        shutil.copy2(src, altp)
                        return alt
                    if filecmp.cmp(altp, src, shallow=False):
                        return alt
            return filename
        if src:
            shutil.copy2(src, dst)
            return filename
        raise FileNotFoundError("素材不存在: %s" % filename)


def match_storyboard(storyboard: dict, matcher: AssetMatcher) -> dict:
    """全剧本匹配。final_v3 格式按 groups 的挂图清单精确匹配；
    旧格式回退 blocks 的实体模糊匹配。返回 {"groups"/"blocks": {...}}。"""
    if storyboard.get("format") in ("final_v3", "h3_markdown"):
        results = {}
        for g in storyboard.get("groups", []):
            slots = {}
            misses = []
            for img in g.get("images", []):
                r = matcher.match_one(img["name"], "场景")
                if r.get("matched"):
                    slots[str(img["slot"])] = r["file"]
                else:
                    misses.append(img["name"])
            results[g["id"]] = {"slots": slots, "misses": misses,
                                "images": g.get("images", [])}
        return {"groups": results}
    # 旧格式
    results = {}
    for blk in storyboard.get("blocks", []):
        if not blk.get("shots"):
            continue
        results[blk["id"]] = matcher.match_block(blk)
    return {"blocks": results}
