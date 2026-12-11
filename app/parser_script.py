# -*- coding: utf-8 -*-
"""剧本解析器：Word (.docx) / Markdown / 纯文本剧本 → 结构化分镜表。

支持两种写法：
  A. 分镜剧本体（与导演台提示词同构）：
       视频 01｜15 秒｜含 2 镜
       出场人物：<Picture 1> 李振 李振音频参考：（中年沉稳男声；放松；低声自语）
       【场景与连续状态】 地点：<Picture 2> 县水利局值班室 时间：深夜 23:12，雨夜 环境：...
       关键道具：<Picture 3> 保温杯、<Picture 3> 值班日志、<Picture 4> 大屏显示器、鼠标
       【分镜】
       △镜头 1｜0.0-7.5 秒｜中景｜平视机位 画面：... 运镜：... 对白：... 声音：...
       △镜头 2｜7.5-15.0 秒｜特写｜平视机位 ...
  B. Markdown 表格：
       | 镜头 | 时长(秒) | 景别 | 人物 | 场景 | 道具 | 画面/提示词 |
       | 1 | 7.5 | 中景 | 李振 | 值班室 | 保温杯 | ... |

输出 storyboard JSON：
{
  "title": "...",
  "blocks": [{
    "id": "b1", "video_no": 1, "declared_seconds": 15.0,
    "characters": [{"name": "李振", "tag": 1, "audio_note": "..."}],
    "scene": {"name": "县水利局值班室", "tag": 2},
    "scene_fields": {"时间": "...", "环境": "..."},
    "props": [{"name": "保温杯", "tag": 3}],
    "shots": [{"no": 1, "start": 0.0, "end": 7.5, "seconds": 7.5,
                "size": "中景", "camera": "平视机位",
                "fields": {"画面": "...", "对白": "..."},
                "text": "原始文本"}],
    "negative_text": "...",
    "raw_text": "..."
  }]
}
"""
from __future__ import annotations

import os
import re

# ────────────────────────── 文本读取 ──────────────────────────

def read_script_text(path: str) -> tuple[str, str]:
    """返回 (全文文本, 标题)。docx 走 python-docx，其余按 utf-8 读。"""
    ext = os.path.splitext(path)[1].lower()
    title = os.path.splitext(os.path.basename(path))[0]
    if ext == ".docx":
        import docx  # python-docx
        d = docx.Document(path)
        parts = []
        for p in d.paragraphs:
            parts.append(p.text)
        for t in d.tables:  # Word 里的表格也算剧本文本（逐行拼接）
            for row in t.rows:
                cells = [c.text.strip() for c in row.cells]
                parts.append("｜".join(cells))
        text = "\n".join(x for x in parts if x.strip())
        if d.core_properties and d.core_properties.title:
            title = d.core_properties.title or title
    else:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            text = f.read()
    return text, title


# ────────────────────────── 正则 ──────────────────────────

RE_BLOCK = re.compile(r"视频\s*(\d+)\s*[｜|]\s*(\d+(?:\.\d+)?)\s*秒")
RE_SHOT = re.compile(
    r"△?\s*镜头\s*(\d+)\s*[｜|]\s*"
    r"([\d.]+)\s*(?:-|–|—|‑|~|～|至|到)\s*([\d.]+)\s*秒\s*"
    r"[｜|]?\s*([^｜|]*)\s*[｜|]?\s*(.*)"
)
RE_SHOT_NO_TIME = re.compile(r"△?\s*镜头\s*(\d+)\s*[｜|]\s*(.*)")
RE_TAGGED = re.compile(r"<\s*Picture\s*(\d+)\s*>")
RE_CHAR = re.compile(
    r"<\s*Picture\s*(\d+)\s*>\s*([\u4e00-\u9fa5A-Za-z0-9·]+)"
    r"(?:\s*\2?音频参考\s*[：:]\s*[（(]([^）)]*)[）)])?"
)
RE_UNTAGGED_CHAR = re.compile(r"(?<!<)([\u4e00-\u9fa5]{2,6})(?=\s|$)")
RE_PROP_ITEM = re.compile(
    r"(?:<\s*Picture\s*(\d+)\s*>\s*)?([\u4e00-\u9fa5A-Za-z0-9·]+)"
)
RE_NEG = re.compile(r"负面提示词\s*[：:]\s*(.*?)(?=\s*【分镜】|$)")
RE_META_TAIL = re.compile(r"（\s*视频结尾\s*）\s*→?\s*衔接至视频\s*\d+\s*$")

SHOT_FIELD_KEYS = ("画面", "运镜", "对白", "声音", "视线与表情", "光影", "承接",
                   "台词", "旁白", "音效", "音乐")
SCENE_FIELD_KEYS = ("时间", "环境", "人物位置", "人物姿态", "人物朝向与视线",
                    "关键道具", "承上状态", "地点")


def _split_fields(text: str, keys) -> dict:
    """按「关键字：」切块，返回 {关键字: 内容}。"""
    pat = re.compile("(" + "|".join(re.escape(k) + r"\s*[：:]" for k in keys) + ")")
    out: dict[str, str] = {}
    parts = pat.split(text)
    cur = None
    for p in parts:
        m = re.match(r"^(.*)\s*[：:]$", p, re.S)
        if m and m.group(1) in keys:
            cur = m.group(1)
            out.setdefault(cur, "")
        elif cur:
            out[cur] = (out[cur] + p).strip()
    return out


def _clean_tagged_names(seg: str):
    """从一段文本中提取 (tag, 名称) 列表，剥掉 <Picture N>。"""
    out = []
    for m in re.finditer(
        r"<\s*Picture\s*(\d+)\s*>\s*([\u4e00-\u9fa5A-Za-z0-9·]+)", seg
    ):
        out.append((int(m.group(1)), m.group(2)))
    if out:
        return out
    # 无标签：按顿号/空格分词
    names = []
    for chunk in re.split(r"[、，, ]+", seg):
        chunk = chunk.strip()
        if chunk and not re.match(r"^[\d.]+$", chunk):
            names.append((None, chunk))
    return names


# ────────────────────────── 分块解析（剧本体） ──────────────────────────

def _parse_blocks_from_text(text: str, title: str) -> list[dict]:
    heads = list(RE_BLOCK.finditer(text))
    blocks = []
    if not heads:
        # 无「视频 N｜N 秒」头：整篇当一个块（分镜用 △镜头 切）
        blocks.append(_parse_one_block(text, 1, None, None))
        if blocks[0]["shots"]:
            blocks[0]["id"] = "b1"
            return blocks
        # 也没有镜头 → 交给 Markdown 表格 / 空块
        return blocks
    for i, h in enumerate(heads):
        # raw_text 从块头开始（含「视频 N｜N 秒」），保证提示词完整
        seg = text[h.start(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        blocks.append(_parse_one_block(seg, int(h.group(1)),
                                       float(h.group(2)), h.group(0)))
    return blocks


def _parse_one_block(seg: str, video_no: int, total_sec, header: str) -> dict:
    blk = {
        "id": "b%d" % video_no,
        "video_no": video_no,
        "declared_seconds": total_sec,
        "header": header or ("视频 %02d" % video_no),
        "characters": [],
        "scene": {"name": "", "tag": None},
        "scene_fields": {},
        "props": [],
        "shots": [],
        "negative_text": "",
        "raw_text": seg,
    }

    m = RE_NEG.search(seg)
    if m:
        blk["negative_text"] = m.group(1).strip()

    # 出场人物
    mc = re.search(r"出场人物\s*[：:](.*?)(?=\s*【|$)", seg, re.S)
    if mc:
        person_seg = mc.group(1)
        # 支持「<Picture 1> 李振 李振音频参考：（…）」连写
        pat = re.compile(
            r"(?:<\s*Picture\s*(\d+)\s*>\s*)?([\u4e00-\u9fa5A-Za-z0-9·]{2,12})"
            r"(?:\s*\2音频参考\s*[：:]\s*[（(]([^）)]*)[）)])?"
        )
        for mm in pat.finditer(person_seg):
            name = mm.group(2)
            if name in ("音频参考", "场景与连续状态"):
                continue
            blk["characters"].append({
                "name": name,
                "tag": int(mm.group(1)) if mm.group(1) else None,
                "audio_note": (mm.group(3) or "").strip(),
            })

    # 场景与连续状态
    ms = re.search(r"【场景与连续状态】(.*?)(?=\s*【分镜】|\s*△|$)", seg, re.S)
    scene_seg = ms.group(1) if ms else seg
    fields = _split_fields(scene_seg, SCENE_FIELD_KEYS)
    blk["scene_fields"] = {k: v for k, v in fields.items() if k != "地点"}
    loc = fields.get("地点", "")
    if loc:
        tl = _clean_tagged_names(loc)
        if tl:
            blk["scene"] = {"name": tl[0][1], "tag": tl[0][0]}
        else:
            blk["scene"] = {"name": loc.strip(), "tag": None}

    # 关键道具（可能出现在场景段或独立行）
    prop_text = fields.get("关键道具", "")
    mp = re.search(r"关键道具\s*[：:]\s*(.*?)(?=\s*承上状态|\s*【|$)", seg, re.S)
    if mp:
        prop_text = mp.group(1)
    if prop_text:
        for tag, name in _clean_tagged_names(prop_text):
            if name and name != "鼠标光标":
                blk["props"].append({"name": name, "tag": tag})

    # 分镜（按 △镜头 切；无 △ 则按「镜头 N」行切）
    storyboard_seg = ""
    md = re.search(r"【分镜】(.*?)$", seg, re.S)
    if md:
        storyboard_seg = md.group(1)
    else:
        # 镜头可能直接跟在后面
        storyboard_seg = seg[seg.find("镜头"):] if "镜头" in seg else ""
    shots_raw = re.split(r"△", storyboard_seg)
    parsed = []
    for s in shots_raw:
        if not s.strip():
            continue
        m = RE_SHOT.search(s)
        if m:
            parsed.append(m)
        else:
            m2 = RE_SHOT_NO_TIME.search(s)
            if m2:
                parsed.append(m2)
    for idx, m in enumerate(parsed):
        if m.re is RE_SHOT:
            no, t0, t1 = int(m.group(1)), float(m.group(2)), float(m.group(3))
            size, rest = m.group(4).strip(), m.group(5)
            start, end = t0, t1
        else:
            no = int(m.group(1))
            rest = m.group(2)
            size = ""
            start, end = None, None
        rest = RE_META_TAIL.sub("", rest.strip())
        f = _split_fields(rest, SHOT_FIELD_KEYS)
        shot = {
            "no": no,
            "start": start,
            "end": end,
            "seconds": round(end - start, 2) if (start is not None and end is not None) else None,
            "size": size,
            "camera": "",
            "fields": f,
            "text": " ".join("%s：%s" % (k, v) for k, v in f.items()) or rest.strip(),
        }
        blk["shots"].append(shot)

    # 补齐缺秒数：优先按块声明总秒均分；否则 5s
    n = len(blk["shots"])
    if n:
        missing = [s for s in blk["shots"] if not s["seconds"]]
        if missing:
            known = sum(s["seconds"] or 0 for s in blk["shots"])
            if total_sec and known < total_sec:
                per = round((total_sec - known) / len(missing), 2)
                for s in missing:
                    s["seconds"] = max(1.0, per)
                    s["_estimated"] = True
            else:
                for s in missing:
                    s["seconds"] = 5.0
                    s["_estimated"] = True
        # 补 start/end 序列
        t = 0.0
        for s in blk["shots"]:
            if s["start"] is None:
                s["start"] = t
            s["end"] = s["start"] + (s["seconds"] or 5.0)
            t = s["end"]
        if total_sec:
            blk["computed_seconds"] = total_sec
        else:
            blk["computed_seconds"] = round(t, 2)
    return blk


# ────────────────────────── Markdown 表格解析 ──────────────────────────

def _parse_markdown_table(text: str) -> list[dict]:
    lines = [l for l in text.splitlines() if l.strip().startswith("|")]
    if len(lines) < 2:
        return []
    header = [c.strip() for c in lines[0].strip("|").split("|")]
    idx = {}
    for want, keys in {
        "no": ("镜头", "镜号", "shot"),
        "seconds": ("时长", "秒"),
        "size": ("景别",),
        "characters": ("人物", "角色"),
        "scene": ("场景", "地点"),
        "props": ("道具",),
        "prompt": ("画面", "提示词", "内容", "描述"),
    }.items():
        for i, h in enumerate(header):
            if any(k in h for k in keys):
                idx[want] = i
                break
    if "prompt" not in idx or "no" not in idx:
        return []
    shots = []
    for line in lines[1:]:
        if re.match(r"^\s*\|[\s:|-]+\|\s*$", line):  # 分隔行
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < len(header):
            cells += [""] * (len(header) - len(cells))

        def g(k):
            return cells[idx[k]].strip() if k in idx else ""
        sec = 5.0
        ms = re.search(r"(\d+(?:\.\d+)?)", g("seconds"))
        if ms:
            sec = float(ms.group(1))
        mchar = re.match(r"([\u4e00-\u9fa5]{2,8})", g("characters"))
        msc = re.match(r"([\u4e00-\u9fa5]{2,12})", g("scene"))
        shots.append({
            "no": int(re.sub(r"\D", "", g("no")) or len(shots) + 1),
            "start": None, "end": None,
            "seconds": sec,
            "size": g("size"), "camera": "",
            "fields": {"画面": g("prompt")},
            "text": g("prompt"),
            "characters_hint": mchar.group(1) if mchar else "",
            "scene_hint": msc.group(1) if msc else "",
            "props_hint": g("props"),
        })
    if not shots:
        return []
    t = 0.0
    for s in shots:
        s["start"] = t
        s["end"] = t + s["seconds"]
        t = s["end"]
    blk = {
        "id": "b1", "video_no": 1, "declared_seconds": round(t, 2),
        "header": "Markdown 表格", "characters": [],
        "scene": {"name": shots[0].get("scene_hint") or "", "tag": None},
        "scene_fields": {}, "props": [], "shots": shots,
        "negative_text": "", "raw_text": text,
    }
    ch = shots[0].get("characters_hint")
    if ch:
        blk["characters"] = [{"name": ch, "tag": None, "audio_note": ""}]
    pr = shots[0].get("props_hint")
    if pr:
        blk["props"] = [{"name": x.strip(), "tag": None}
                        for x in re.split(r"[、，,]", pr) if x.strip()]
    return [blk]


# ────────────────────────── 入口 ──────────────────────────

def parse_script(path: str) -> dict:
    """统一入口：按内容特征自动选择解析器（最终版格式优先）。"""
    text = open(path, encoding="utf-8-sig", errors="replace").read()
    from .parser_h3 import parse_h3
    h3 = parse_h3(text, path)
    if h3 is not None:
        return h3
    if re.search(r"^## 组[0-9A-Z]+", text, re.M) and "**挂图**" in text:
        from .parser_final import parse_final_storyboard
        return parse_final_storyboard(path)
    return _legacy_parse(path)


def _legacy_parse(path: str) -> dict:
    text, title = read_script_text(path)
    blocks = _parse_blocks_from_text(text, title)
    if (not blocks) or all(not b["shots"] for b in blocks):
        blocks = _parse_markdown_table(text)
    # 兜底：整篇一段无镜头 → 单镜头块
    if not blocks:
        blocks = [{
            "id": "b1", "video_no": 1, "declared_seconds": None,
            "header": "", "characters": [], "scene": {"name": "", "tag": None},
            "scene_fields": {}, "props": [],
            "shots": [], "negative_text": "", "raw_text": text,
        }]
    total = sum(round(s["seconds"] or 0) for b in blocks for s in b["shots"])
    return {
        "title": title,
        "source": os.path.basename(path),
        "total_seconds": round(total, 2),
        "total_shots": sum(len(b["shots"]) for b in blocks),
        "blocks": blocks,
    }


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(parse_script(sys.argv[1]), ensure_ascii=False, indent=2))
