# -*- coding: utf-8 -*-
"""按提示词里的声源、台词和时间段检查音轨。"""
from __future__ import annotations

from difflib import SequenceMatcher
import re
import unicodedata


_TAGGED = re.compile(r"<d>\s*(?:\[([^\]\n]+)\]\s*)?(.*?)</d>", re.I | re.S)
_VOICE_SOURCE = re.compile(
    r"语音盒|语音播报|广播|画外音|扬声器|对讲|播音|\b(?:voice[ -]?box|"
    r"device voice|speaker grille|loudspeaker|broadcast|intercom|radio voice|"
    r"voice[ -]?over|off[- ]screen voice)\b", re.I,
)
_SUBJECT = re.compile(r"<Subject\s+(\d+)>", re.I)
_TIME = re.compile(
    r"(\d{1,2}:\d{2}(?:\.\d{1,3})?)\s*[–—~至-]\s*"
    r"(\d{1,2}:\d{2}(?:\.\d{1,3})?)"
)


def _seconds(value):
    minutes, seconds = value.split(":")
    return int(minutes) * 60 + float(seconds)


def speech_targets(prompt):
    """Extract each scripted line and its own source, with optional timing."""
    definitions = re.split(r"(?im)^\s*(?:summary|retention_analysis|detailed_description)\s*$",
                           prompt, maxsplit=1)[0]
    devices = {
        match.group(1)
        for line in definitions.splitlines()
        if (match := _SUBJECT.match(line.strip())) and _VOICE_SOURCE.search(line)
    }
    targets = []
    prior_end = 0
    for match in _TAGGED.finditer(prompt):
        prefix = prompt[prior_end:match.start()].rstrip()
        prior_end = match.end()
        # Read the cue ending at this tag, rather than a previous shot's description.
        cue = prefix.splitlines()[-1] if prefix else ""
        times = _TIME.search(cue)
        start, end = (_seconds(t) for t in times.groups()) if times else (None, None)
        if start is not None and end <= start:
            start = end = None
        device = bool(_VOICE_SOURCE.search(cue) or devices.intersection(_SUBJECT.findall(cue)))
        if match[2].strip():
            targets.append({
                "text": match[2].strip(), "source": "device" if device else "character",
                "start": start, "end": end, "language": (match[1] or "").lower(),
            })
    if targets:
        return targets
    for match in re.finditer(r"说台词「([^」]+)」", prompt):
        cue = prompt[prompt.rfind("\n", 0, match.start()) + 1:match.start()]
        targets.append({
            "text": match[1], "source": "device" if _VOICE_SOURCE.search(cue) else "character",
            "start": None, "end": None, "language": "",
        })
    return targets


def speech_source(targets):
    sources = {line["source"] for line in targets}
    return ("device" if sources == {"device"} else
            "character" if sources == {"character"} else "mixed")


def _normalized(text):
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


def _matches(expected, heard):
    if expected in heard:
        return True
    # Allow a small recognition error in a longer line. Short lines must match exactly.
    if len(expected) < 7:
        return False
    size = len(expected)
    if any(
        SequenceMatcher(None, expected, heard[i:i + length], autojunk=False).ratio() >= 0.83
        for length in range(size - 2, size + 3)
        for i in range(max(0, len(heard) - length + 1))
    ):
        return True
    if not re.fullmatch(r"[\u3400-\u9fff]+", expected):
        return False
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return False
    # Proper names and stylized device voices often transcribe as different characters
    # with the same syllables. Require a complete syllable match.
    expected_sound = lazy_pinyin(expected, style=Style.NORMAL)
    heard_sound = lazy_pinyin(heard, style=Style.NORMAL, errors=lambda chars: list(chars))
    return any(heard_sound[i:i + size] == expected_sound
               for i in range(len(heard_sound) - size + 1))


def _quiet(audio, target):
    if audio.get("reason") in ("无音轨", "音轨为空"):
        return True
    windows = audio.get("windows", [])
    if target["start"] is not None:
        windows = [window for window in windows
                   if window["t"] < target["end"] and window["t"] + 0.5 > target["start"]]
    return bool(windows) and all(window["rms"] < 0.005 for window in windows)


def check_scripted_speech(path, targets, audio):
    """Confirm scripted words in the audio, or flag uncertainty without forcing a rerun."""
    source = speech_source(targets)
    label = {"device": "设备播报", "character": "人物对白", "mixed": "播报与对白"}[source]
    result = {"source": source, "label": label, "dialogues": [t["text"] for t in targets]}
    if all(_quiet(audio, target) for target in targets):
        return {**result, "ok": False, "reason": f"{label}缺失，预定发声时段静音或无音轨"}

    languages = {
        "zh" if "chinese" in target["language"] or re.search(r"[\u3400-\u9fff]", target["text"])
        else "en" if "english" in target["language"] else None
        for target in targets
    }
    language = next(iter(languages)) if len(languages) == 1 else None
    try:
        from .qc_speech import transcribe
        words = transcribe(path, language)
    except Exception as error:
        return {**result, "ok": None, "reason": f"{label}待听审：离线识别不可用",
                "diagnostic": str(error)}

    transcript = "".join(word for _, _, word in words).strip()
    matches = []
    untimed = _normalized(transcript)
    cursor = 0
    for target in targets:
        expected = _normalized(target["text"])
        if target["start"] is not None:
            heard = _normalized("".join(word for start, end, word in words
                                         if start < target["end"] + 0.45 and end > target["start"] - 0.45))
            matches.append(bool(expected) and _matches(expected, heard))
        else:
            pos = untimed.find(expected, cursor) if expected else -1
            matches.append(pos >= 0)
            if pos >= 0:
                cursor = pos + len(expected)
    result.update(transcript=transcript, matched=sum(matches))
    if all(matches):
        if all(target["start"] is not None for target in targets):
            extra = _normalized("".join(word for start, end, word in words
                                          if not any(start < target["end"] + 0.65
                                                     and end > target["start"] - 0.65 for target in targets)))
            if len(extra) >= 4:
                return {**result, "ok": None, "reason": f"{label}已匹配，预定时段外疑似有额外人声，待听审"}
        return {**result, "ok": True, "note": f"{label}内容核对通过（{len(targets)} 句）"}
    if any(not matched and _quiet(audio, target) for matched, target in zip(matches, targets)):
        return {**result, "ok": False, "reason": f"{label}有台词未播出，预定时段静音"}
    return {**result, "ok": None,
            "reason": f"{label}待听审：自动识别核对 {sum(matches)} / {len(targets)} 句"}


def extract_dialogue(prompt: str) -> list[str]:
    """从提示词中提取所有台词（说台词「…」形式）。"""
    tagged = re.findall(r"<d>\s*(?:\[[^\]\n]+\]\s*)?(.*?)</d>", prompt, re.S)
    return [line.strip() for line in tagged] or re.findall(r"说台词「([^」]+)」", prompt)


def estimate_voice_seconds(dialogues: list[str]) -> tuple[float, float]:
    """估算台词自然朗读时长区间（秒）。返回 (下限, 上限)。

    语速参考（中文）：
      慢情绪 3.2-3.8 字/秒；自然 3.8-4.6；紧张 4.6-5.2；紧急 5.2-5.6
    取自然到紧张的区间估计。

    注意：多段台词可能是「顺序播放」也可能是「择一播放」（如广播切段），
    因此下限按最长单段估算（保守），上限按全部求和（宽松）。
    """
    if not dialogues:
        return (0.0, 0.0)
    longest = max(len(d) for d in dialogues)
    total = sum(len(d) for d in dialogues)
    # 下限：只有最长那段被播出（广播切换类场景常见）
    lo = longest / 5.2
    lo = max(0.6, lo - 0.4)
    # 上限：全部台词都播出
    hi = total / 3.2 + 1.2
    return (round(lo, 1), round(hi, 1))


def verify_dialogue_group(prompt: str, voice_seconds: float) -> dict:
    """验证台词组：人声时长是否合理。"""
    ds = extract_dialogue(prompt)
    if not ds:
        # 无「说台词」标记，但可能是广播/终端类合法人声场景
        if _has_legal_voice_source(prompt):
            return {"ok": True,
                    "note": "无台词标记，但声明了合法人声源（广播/终端），人声 %.1fs 可接受" % voice_seconds,
                    "dialogues": [], "legal_source": True}
        return {"ok": True, "note": "无台词标记（非台词组）", "dialogues": []}
    lo, hi = estimate_voice_seconds(ds)
    if voice_seconds < lo * 0.5:
        return {"ok": False, "reason": "人声过短（%.1fs < 预期 %.1fs）"
                "可能没说出台词" % (voice_seconds, lo),
                "dialogues": ds, "expected": (lo, hi),
                "voice": voice_seconds}
    if voice_seconds > hi * 1.8:
        return {"ok": False, "reason": "人声过长（%.1fs > 预期 %.1fs）"
                "可能多说了内容" % (voice_seconds, hi),
                "dialogues": ds, "expected": (lo, hi),
                "voice": voice_seconds}
    return {"ok": True, "note": "人声时长合理 %.1fs（预期 %.1f-%.1fs）"
            % (voice_seconds, lo, hi),
            "dialogues": ds, "expected": (lo, hi),
            "voice": voice_seconds}


# 合法人声源关键词（广播/终端/电话扬声器等是剧本明确要求的声源）
LEGAL_VOICE_KEYWORDS = ("终端预警广播声", "广播声", "终端广播", "画外音",
                        "电话扬声器", "扬声器传出", "对讲")


def _has_legal_voice_source(prompt: str) -> bool:
    """提示词是否声明了合法的人声源（非人物对话）。"""
    for line in prompt.splitlines():
        if re.search(r"\b(?:no|without)\s+(?:\w+\s+){0,2}(?:voice|speech|broadcast)\b|"
                     r"(?:无|禁止|没有)(?:设备|人物)?(?:人声|播报|广播|画外音)", line, re.I):
            continue
        if any(k in line for k in LEGAL_VOICE_KEYWORDS) or (
                _VOICE_SOURCE.search(line)
                and re.search(r"播报|传出|响起|\b(?:announces|says|audible|heard)\b", line, re.I)):
            return True
    return False


if __name__ == "__main__":
    # 组03B 实测
    p = "他面对电话自然口播，先说台词「白龙河站？我是县防办李振！」，语速急促"
    print("台词:", extract_dialogue(p))
    print("预期时长:", estimate_voice_seconds(extract_dialogue(p)))
    print("实测 4.0s →", verify_dialogue_group(p, 4.0))

    print()
    # 组01A 实测
    p2 = "他面对日志轻声自然口播，先说台词「二十三时十二分，全站正常。」"
    print("台词:", extract_dialogue(p2))
    print("预期:", estimate_voice_seconds(extract_dialogue(p2)))
