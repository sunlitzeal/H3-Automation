# -*- coding: utf-8 -*-
"""全片最终质检：用最新规则重判所有成片，输出合格报告。

质检规则（最终版）：
  1. 静态组（无台词无合法声源）→ 人声必须 ≤1.0s
  2. 台词组 → 人声时长落在 [最长单段/5.2, 全部/3.2 + 1.2] 区间
  3. 合法声源组（广播/终端/画外音）→ 人声不限
  4. 画面：空白帧 ≤30%，静止帧（暗场豁免后）≤阈值
"""
import json
import os
import sys

sys.path.insert(0, r"F:\ProductScript\liucheng")

import requests

from app.qc_check import analyze_audio, analyze_frames
from app.qc_dialogue import (_has_legal_voice_source, extract_dialogue,
                             verify_dialogue_group)

B = "http://127.0.0.1:8787"
OUT_DIR = r"D:\ComfyUI-aki-v1.7\ComfyUI\output"

PID = sys.argv[1] if len(sys.argv) > 1 else "20261124_221530_c35499"


def main():
    st = requests.get(B + f"/api/projects/{PID}", timeout=20).json()
    sb = st["storyboard"]
    prompts = {g["id"]: g["prompt"] for g in sb["groups"]}
    blocks = st["state"].get("blocks", {}) or {}

    rows = []
    for g in sb["groups"]:
        gid = g["id"]
        b = blocks.get(gid, {})
        if b.get("status") not in ("done", "qc_failed"):
            continue
        final = b.get("final") or {}
        fn = final.get("filename")
        if not fn:
            rows.append({"group": gid, "ok": False, "reason": "无成片文件"})
            continue
        path = os.path.join(OUT_DIR, final.get("subfolder", ""), fn)
        if not os.path.isfile(path):
            rows.append({"group": gid, "ok": False, "reason": "文件不存在"})
            continue

        p = prompts.get(gid, "")
        a = analyze_audio(path)
        f = analyze_frames(path)
        has_dlg = "说台词" in p
        legal = _has_legal_voice_source(p)

        if has_dlg:
            dv = verify_dialogue_group(p, a.get("voice_seconds", 0))
            typ = "台词"
            audio_ok = dv.get("ok", False)
            note = dv.get("note") or dv.get("reason", "")
        elif legal:
            typ = "合法声源"
            audio_ok = True
            note = "声明了合法人声源，人声 %.1fs 可接受" % a.get("voice_seconds", 0)
        else:
            typ = "静音"
            audio_ok = a.get("voice_seconds", 0) <= 1.0
            note = "人声 %.1fs（要求 ≤1.0s）" % a.get("voice_seconds", 0)

        ok = audio_ok and f.get("ok", False)
        reasons = []
        if not audio_ok:
            reasons.append("音频:" + note)
        if not f.get("ok"):
            reasons.append("画面:" + f.get("reason", "?"))

        rows.append({
            "group": gid, "type": typ, "file": fn, "ok": ok,
            "voice": a.get("voice_seconds", 0),
            "total": a.get("total_seconds", 0),
            "blank": f.get("blank_ratio", 0),
            "still": f.get("still_ratio", 0),
            "mean_std": f.get("mean_std", 0),
            "dark": f.get("dark_scene", False),
            "note": note, "reasons": reasons,
        })

    print("=" * 96)
    print("全片最终质检报告（剧本：三分钟）")
    print("=" * 96)
    print("%-7s %-10s %-36s %-11s %s" % ("组", "类型", "成片", "人声/总长", "判定"))
    print("-" * 96)
    ok_n = 0
    for r in rows:
        if "file" not in r:
            print("%-7s %-10s %-36s %-11s ✗ %s" % (
                r["group"], "-", "-", "-", r.get("reason", "")))
            continue
        mark = "✓" if r["ok"] else "✗"
        if r["ok"]:
            ok_n += 1
        print("%-7s %-10s %-36s %4.1f/%.1fs  %s%s" % (
            r["group"], r["type"], r["file"][:36],
            r["voice"], r["total"], mark,
            ("  " + " | ".join(r["reasons"])) if r["reasons"] else ""))
    print("-" * 96)
    print("合格: %d / %d" % (ok_n, len(rows)))

    # 分类统计
    from collections import Counter
    tc = Counter(r.get("type", "-") for r in rows if "file" in r)
    print("\n分类统计: " + " | ".join("%s %d" % (k, v) for k, v in tc.items()))

    # 静音组零人声验证
    silent = [r for r in rows if r.get("type") == "静音" and "file" in r]
    if silent:
        mx = max(r["voice"] for r in silent)
        print("静音组人声最大值: %.1fs（%d 组全部 ≤1.0s: %s）" % (
            mx, len(silent), "是" if mx <= 1.0 else "否"))

    json.dump(rows, open(r"F:\ProductScript\liucheng\projects\%s\qc_final.json" % PID,
                         "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n报告已保存: projects\\%s\\qc_final.json" % PID)
    return 0 if ok_n == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
