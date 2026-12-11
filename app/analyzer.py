# -*- coding: utf-8 -*-
"""剧本分析器：原始剧本 → 场 → 镜头 → 配图需求。

设计原则：
  1. 只做「结构分析」，不写分镜提示词（提示词由后续步骤统一按格式生成）
  2. 每个镜头给出：所属场/视频、时间区间、秒数、景别、机位、人物、场景、道具、
     是否有台词、情绪、动作摘要
  3. 每个镜头给出「需要的图」清单（人物/场景/道具），供自动关联素材

剧本格式识别（宽松匹配，兼容多版写法）：
  场标记：`### 场 1｜...` 或 `场1 | ...` 或 `场 1｜`
  时间码：`00:00‑00:15（15s）` / `00:00-00:15` / `(15s)`
  画面块：`【画面】...`
  台词：  `李振（低声自语）：...` / `某某：...`

分析参数（config.analysis）：
  max_shot_seconds   单镜最大秒数，超过切分（默认 8.0）
  min_shot_seconds   单镜最小秒数，太短合并（默认 2.0）
  target_shot_seconds 目标镜长，用于均分（默认 6.0）
  cut_on_dialogue    台词换人时切镜（默认 True）
  cut_on_scene_change 场景变化必须切镜（默认 True）
  cut_on_action_beat 动作节拍切镜（默认 True）
"""
from __future__ import annotations

import os
import re

# ── 默认分析参数 ──
DEFAULT_ANALYSIS = {
    "max_shot_seconds": 8.0,
    "min_shot_seconds": 2.0,
    "target_shot_seconds": 6.0,
    "cut_on_dialogue": True,
    "cut_on_scene_change": True,
    "cut_on_action_beat": True,
}

RE_SCENE = re.compile(
    r"^[>\s#]*场\s*(\d+)\s*[｜|]\s*([^\n｜|]+)"
    r"(?:[｜|]\s*([0-9]{1,2}:[0-9]{2})\s*[-‑–—~～]\s*([0-9]{1,2}:[0-9]{2}))?"
    r"(?:[^\n]*?[（(]([0-9.]+)\s*s[）)])?(?:[｜|]([^\n]*))?",
    re.M)

RE_DIALOGUE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z]{1,12})\s*[（(]([^）)]{0,40})[）)]\s*[：:]\s*"
    r"([^\n【】]{2,200})")

RE_PICTURE_BLOCK = re.compile(r"【([^】]{2,10})】")

# 只有这些才是真正的结构标记；其余【xx】是正文内容（如【白龙河站 10 分钟涨幅 19cm】）
KNOWN_BEAT_KINDS = ("画面", "镜头钩子", "道具细节", "表演细节", "蒙太奇快切",
                    "快速碎镜头", "张婶前置伏笔", "情绪核心", "场景", "分镜",
                    "声音", "台词", "备注", "字幕", "旁白")

# 景别关键词
SHOT_SIZES = ("大远景", "远景", "全景", "中景", "中近景", "近景", "特写", "大特写", "微特写")
# 情绪关键词
EMOTIONS = ("松弛", "平静", "迟疑", "不安", "警觉", "惊悚", "沉重", "决断", "焦灼",
            "隐忧", "急迫", "揪心", "希望", "慌乱", "紧张", "恐惧")


def tc_to_seconds(tc: str) -> float:
    """'01:23' → 83.0"""
    try:
        m, s = tc.split(":")
        return int(m) * 60 + int(s)
    except Exception:
        return 0.0


def detect_shot_size(text: str) -> str:
    for s in SHOT_SIZES:
        if s in text:
            return s
    return ""


def detect_emotion(text: str) -> str:
    for e in EMOTIONS:
        if e in text:
            return e
    return ""


def split_dialogue(pic_text: str) -> list[dict]:
    """从画面块中提取台词行。"""
    out = []
    for m in RE_DIALOGUE.finditer(pic_text):
        out.append({
            "speaker": m.group(1).strip(),
            "note": m.group(2).strip(),
            "line": m.group(3).strip(),
        })
    return out


def parse_scenes(text: str) -> list[dict]:
    """按场切分原始剧本。"""
    heads = list(RE_SCENE.finditer(text))
    scenes = []
    for i, m in enumerate(heads):
        start = m.end()
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[start:end]

        no = int(m.group(1))
        loc_raw = (m.group(2) or "").strip()
        # 地点/时间/内外：'县水利局值班室　夜　内'
        parts = [p for p in re.split(r"[\s　]+", loc_raw) if p]
        location = parts[0] if parts else loc_raw
        time_of_day = parts[1] if len(parts) > 1 else ""
        interior = parts[2] if len(parts) > 2 else ""

        dur = float(m.group(5)) if m.group(5) else 0.0
        if not dur and m.group(3) and m.group(4):
            dur = tc_to_seconds(m.group(4)) - tc_to_seconds(m.group(3))

        emo_raw = (m.group(6) or "")
        scenes.append({
            "scene_no": no,
            "location": location,
            "time_of_day": time_of_day,
            "interior": interior,
            "duration": round(dur, 1),
            "emotion": detect_emotion(emo_raw) or "",
            "emotion_note": re.sub(r"^情绪核心[：:]\s*", "", emo_raw).strip(),
            "body": body.strip(),
        })
    return scenes


def extract_beats(body: str) -> list[dict]:
    """把一场正文拆成「节拍」：每个【画面】类标记块 + 台词 + 钩子。

    注意：只把 KNOWN_BEAT_KINDS 里的【xx】当结构标记；
    其他【xx】（如【白龙河站 10 分钟涨幅 19cm】）是正文内容，不切分。
    """
    marks = [m for m in RE_PICTURE_BLOCK.finditer(body)
             if m.group(1).strip() in KNOWN_BEAT_KINDS]
    if not marks:
        dlg = split_dialogue(body)
        return [{"kind": "画面", "text": body.strip(), "dialogues": dlg,
                 "shot_size": detect_shot_size(body)}]

    beats = []
    # 第一个标记之前的内容也算一个节拍
    if marks[0].start() > 0:
        head = body[:marks[0].start()].strip()
        if head:
            beats.append({"kind": "画面", "text": head,
                          "dialogues": split_dialogue(head),
                          "shot_size": detect_shot_size(head)})

    for i, m in enumerate(marks):
        start = m.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        seg = body[start:end].strip()
        kind = m.group(1).strip()
        if not seg:
            continue
        beats.append({
            "kind": kind,
            "text": seg,
            "dialogues": split_dialogue(seg),
            "shot_size": detect_shot_size(seg),
        })
    return beats


def split_shots(scene: dict, params: dict) -> list[dict]:
    """把一场拆成若干镜头。

    切镜依据（优先级从高到低）：
      1. 结构标记（【画面】【镜头钩子】等）各自成镜
      2. 台词换人 → 切镜
      3. 视觉节拍：句号切句后，视觉主体变化的句子另起一镜（避免把 8 句同场景
         内容均分成 8 个一样的镜头）
      4. 单镜超过 max_shot_seconds → 再切
      5. 太短且无台词的相邻镜头合并
    """
    total = scene["duration"] or 0.0
    beats = extract_beats(scene["body"])
    if not beats:
        return []

    # 先把每个节拍按「视觉节拍」细分成若干子节拍（按句 + 台词位置）
    subbeats = []
    for b in beats:
        subbeats.extend(_subdivide(b, params))

    # 按文字权重分配秒数
    weights = []
    for b in subbeats:
        w = max(1.0, len(b["text"]) / 16.0)
        if b.get("dialogues"):
            w += 1.5
        weights.append(w)
    wsum = sum(weights) or 1.0

    shots = []
    for b, w in zip(subbeats, weights):
        dur = total * w / wsum if total else params["target_shot_seconds"]
        shots.append(_mk_shot(scene, b["kind"], b["text"],
                              b.get("dialogues") or [], dur, params))

    shots = _enforce_limits(shots, params)

    # 计算时间轴
    t = 0.0
    for i, s in enumerate(shots, 1):
        s["no"] = i
        s["start"] = round(t, 2)
        s["end"] = round(t + s["seconds"], 2)
        t += s["seconds"]

    # 若与场总时长差异大，按比例校正
    if total and t:
        k = total / t
        if abs(k - 1.0) > 0.05:
            t = 0.0
            for s in shots:
                s["seconds"] = round(s["seconds"] * k, 2)
                s["start"] = round(t, 2)
                s["end"] = round(t + s["seconds"], 2)
                t += s["seconds"]

    return shots


def _subdivide(beat: dict, params: dict) -> list[dict]:
    """把一个节拍细分为视觉子节拍。

    - 有台词的节拍：按台词位置切，每句台词一个子节拍（台词前的画面描述
      并入第一个子节拍）
    - 无台词的节拍：按句号切句，每 1-2 句一个子节拍
    """
    text = beat["text"]
    kind = beat["kind"]
    dlgs = beat.get("dialogues") or []

    if dlgs:
        # 按台词在原文中的位置切段
        segs = []
        last = 0
        for d in dlgs:
            # 找该台词在文本中的位置
            idx = text.find(d["line"][:8], last)
            if idx < 0:
                idx = text.find(d["speaker"], last)
            if idx < 0:
                idx = last
            prefix = text[last:idx].strip()
            segs.append({"kind": kind, "text": (prefix + " " if prefix else "")
                         + _dlg_str(d), "dialogues": [d],
                         "shot_size": detect_shot_size(text),
                         "camera": detect_camera(text)})
            last = idx + len(d["line"])
        tail = text[last:].strip()
        if tail and segs:
            segs[-1]["text"] += " " + tail
        return segs or [beat]

    # 无台词：按句切
    sents = _split_by_sentence(text)
    if len(sents) <= 1:
        return [beat]
    # 每 1-2 句一个镜头（短句合并）
    out = []
    buf = ""
    for s in sents:
        buf = (buf + s) if buf else s
        if len(buf) >= 24:
            out.append({"kind": kind, "text": buf,
                        "dialogues": [],
                        "shot_size": detect_shot_size(buf),
                        "camera": detect_camera(buf)})
            buf = ""
    if buf:
        if out:
            out[-1]["text"] += buf
        else:
            out.append({"kind": kind, "text": buf, "dialogues": [],
                        "shot_size": detect_shot_size(buf),
                        "camera": detect_camera(buf)})
    return out


def _dlg_str(d: dict) -> str:
    note = "（%s）" % d["note"] if d.get("note") else ""
    return "%s%s：%s" % (d["speaker"], note, d["line"])


def _mk_shot(scene, kind, text, dialogues, dur, params) -> dict:
    return {
        "kind": kind,
        "location": scene["location"],
        "time_of_day": scene["time_of_day"],
        "interior": scene["interior"],
        "shot_size": detect_shot_size(text),
        "camera": detect_camera(text),
        "emotion": scene["emotion"],
        "seconds": round(max(params["min_shot_seconds"], dur), 2),
        "text": text,
        "dialogues": dialogues,
        "has_dialogue": bool(dialogues),
    }


RE_CAMERA = re.compile(
    r"(固定机位|航拍|俯拍|仰拍|平视|侧面|侧前|正面|背面|微俯|微仰|"
    r"推近|拉远|摇镜|跟拍|手持|稳定器|远景机位)")


def detect_camera(text: str) -> str:
    m = RE_CAMERA.search(text)
    return m.group(1) if m else ""


def _split_by_sentence(text: str) -> list[str]:
    """按句号/感叹号/问号切句，用于把长段落拆成多个视觉节拍。"""
    parts = re.split(r"(?<=[。！？])", text)
    return [p.strip() for p in parts if p.strip()]


def _enforce_limits(shots: list[dict], params: dict) -> list[dict]:
    max_s = params["max_shot_seconds"]
    min_s = params["min_shot_seconds"]
    out = []
    for s in shots:
        # 过长 → 均分
        if s["seconds"] > max_s * 1.5:
            n = int(round(s["seconds"] / params["target_shot_seconds"])) or 2
            per = s["seconds"] / n
            for k in range(n):
                c = dict(s)
                c["seconds"] = round(per, 2)
                c["part"] = "%d/%d" % (k + 1, n)
                out.append(c)
        else:
            out.append(s)
    # 过短 → 与前一个合并
    merged = []
    for s in out:
        if merged and s["seconds"] < min_s and not s["has_dialogue"] and not merged[-1]["has_dialogue"]:
            merged[-1]["seconds"] = round(merged[-1]["seconds"] + s["seconds"], 2)
            merged[-1]["text"] += "\n" + s["text"]
            continue
        merged.append(s)
    return merged


def build_shot_list(scenes: list[dict], params: dict) -> list[dict]:
    """场 → 镜头列表，附全局编号与所属视频号。"""
    all_shots = []
    video_no = 0
    for sc in scenes:
        video_no += 1
        shots = split_shots(sc, params)
        for s in shots:
            s["video_no"] = video_no
            s["scene_no"] = sc["scene_no"]
            s["shot_id"] = "V%02d-S%02d" % (video_no, s["no"])
            all_shots.append(s)
    return all_shots


def analyze_script(path: str, params: dict | None = None) -> dict:
    """剧本 → 结构化分析结果。"""
    p = dict(DEFAULT_ANALYSIS)
    if params:
        p.update({k: v for k, v in params.items() if v is not None})

    text, title = _read(path)
    scenes = parse_scenes(text)
    shots = build_shot_list(scenes, p)

    # 给每个镜头挂上「需要的图」
    for s in shots:
        s["need_images"] = infer_need_images(s)

    return {
        "title": title,
        "source": os.path.basename(path),
        "format": "analysis_v1",
        "params": p,
        "total_scenes": len(scenes),
        "total_shots": len(shots),
        "total_seconds": round(sum(s["seconds"] for s in shots), 1),
        "scenes": [{
            "scene_no": s["scene_no"],
            "location": s["location"],
            "time_of_day": s["time_of_day"],
            "interior": s["interior"],
            "duration": s["duration"],
            "emotion": s["emotion"],
            "shot_count": len([x for x in shots if x["scene_no"] == s["scene_no"]]),
        } for s in scenes],
        "shots": shots,
    }


# 常用道具/设备关键词（用于从正文提取需要挂的道具图）
PROP_WORDS = ("保温杯", "值班日志", "大屏", "显示器", "手机", "鼠标", "键盘",
              "语音终端", "语音盒", "终端", "壁挂", "桌面", "应急播报",
              "雨衣", "手电", "安全帽", "对讲机", "文件", "印章", "表格",
              "茶杯", "水杯", "椅子", "办公桌", "文件夹", "雨伞")

# 人物角色关键词
ROLE_WORDS = ("李振", "带班领导", "同事", "刘长海", "张秀兰", "张婶", "村民",
              "老人", "孩童", "男子", "女子", "领导", "值班员", "村书记")


def infer_need_images(shot: dict) -> list[dict]:
    """推断该镜头需要挂哪些参考图。返回 [{type, name, reason}]。"""
    out = []
    text = shot.get("text", "")

    # 场景（必挂）
    if shot.get("location"):
        out.append({"type": "场景", "name": shot["location"],
                    "reason": "镜头所在场景", "required": True})

    # 人物：优先看台词说话人，其次看正文提到的角色
    speakers = [d["speaker"] for d in (shot.get("dialogues") or [])]
    people = []
    for sp in speakers:
        if sp and sp not in people:
            people.append(sp)
    for rw in ROLE_WORDS:
        if rw in text and rw not in people:
            people.append(rw)
    for p in people[:3]:
        out.append({"type": "人物", "name": p,
                    "reason": "台词说话人" if p in speakers else "正文提及",
                    "required": p in speakers})

    # 道具
    props = [w for w in PROP_WORDS if w in text]
    for pr in props[:4]:
        out.append({"type": "道具", "name": pr, "reason": "正文提及",
                    "required": False})

    return out


def _read(path: str) -> tuple[str, str]:
    ext = os.path.splitext(path)[1].lower()
    title = os.path.splitext(os.path.basename(path))[0]
    if ext == ".docx":
        import docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append("｜".join(c.text.strip() for c in row.cells))
        text = "\n".join(x for x in parts if x.strip())
    else:
        text = open(path, encoding="utf-8-sig", errors="replace").read()
    return text, title


if __name__ == "__main__":
    import json
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else \
        r"F:\水利水文总剧本素材\剧本一剧情\一\剧本.md"
    r = analyze_script(path)
    print("标题:", r["title"])
    print("场数:", r["total_scenes"], "| 镜头数:", r["total_shots"],
          "| 总秒:", r["total_seconds"])
    print()
    for sc in r["scenes"]:
        shots = [s for s in r["shots"] if s["scene_no"] == sc["scene_no"]]
        print("场%d %s (%s) %.0fs → %d 镜" % (
            sc["scene_no"], sc["location"], sc["emotion"], sc["duration"],
            len(shots)))
        for s in shots:
            dlg = "🗣" + "/".join(d["speaker"] for d in s["dialogues"]) if s["dialogues"] else ""
            print("   %s %5.1f-%5.1fs %4.1fs %-6s %s %s" % (
                s["shot_id"], s["start"], s["end"], s["seconds"],
                s["shot_size"] or "-", s["kind"], dlg))
