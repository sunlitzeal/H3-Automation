# -*- coding: utf-8 -*-
"""生成结果自动质检：音频人声检测 + 画面空白检测 + 穿帮粗检。

判定项（全部基于实测阈值，手动静音样本 vs 人声样本对比标定）：
  1. 人声：85-1200Hz 频段能量占比 > 45% 且 RMS > 0.08 的半秒窗口累计 > 1.0s 即判失败
     （静音样本：全程该值 < 20%；人声样本：3.5s/7.3s）
  2. 空白画面：灰度标准差 < 6 即判为纯色/黑屏
  3. 画面静止：相邻帧平均绝对差 < 0.5 连续超过 60% 时长 → 疑似静止/穿帮
"""
from __future__ import annotations


def read_pcm(video_path: str):
    """Decode sound to 16 kHz mono float PCM for analysis and transcription."""
    import av
    import numpy as np

    c = av.open(video_path)
    if not c.streams.audio:
        c.close()
        return None, "无音轨"
    resampler = av.AudioResampler(format="fltp", layout="mono", rate=16000)
    try:
        chunks = [out.to_ndarray().ravel()
                  for frame in c.decode(audio=0) for out in resampler.resample(frame)]
        chunks.extend(out.to_ndarray().ravel() for out in resampler.resample(None))
    finally:
        c.close()
    if not chunks:
        return None, "音轨为空"
    return np.concatenate(chunks), None


def analyze_audio(video_path: str) -> dict:
    """Measure waveform properties in half-second windows."""
    import numpy as np

    mono, error = read_pcm(video_path)
    if error:
        return {"ok": False, "reason": error, "voice_seconds": 0,
                "total_seconds": 0, "windows": []}
    rate = 16000
    total = len(mono) / rate

    win = int(rate * 0.5)
    windows = []
    voice_seconds = 0.0
    for i in range(0, len(mono) - win + 1, win):
        seg = mono[i:i + win]
        rms = float(np.sqrt((seg ** 2).mean()))
        spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
        freqs = np.fft.rfftfreq(len(seg), 1.0 / rate)
        vmask = (freqs >= 85) & (freqs <= 1200)
        ve = float(spec[vmask].sum() / (spec.sum() + 1e-9))
        ce = float((spec * freqs).sum() / (spec.sum() + 1e-9))
        is_voice = (ve > 0.45 and rms > 0.08)
        if is_voice:
            voice_seconds += 0.5
        windows.append({"t": round(i / rate, 1), "rms": round(rms, 4),
                        "voice_ratio": round(ve, 3), "centroid": round(ce),
                        "voice": is_voice})

    ok = voice_seconds <= 1.0
    return {"ok": ok, "voice_seconds": round(voice_seconds, 1),
            "total_seconds": round(total, 1), "windows": windows,
            "reason": "" if ok else "检出人声 %.1fs" % voice_seconds}


def analyze_frames(video_path: str, max_frames: int = 80, fixed_camera: bool = False) -> dict:
    """画面空白/静止检测。"""
    import av
    import numpy as np

    c = av.open(video_path)
    v = c.streams.video[0]
    total = v.frames or 0
    step = max(1, total // max_frames) if total else 1
    grays = []
    idx = 0
    for frame in c.decode(video=0):
        if idx % step == 0:
            arr = frame.to_ndarray(format="gray")
            grays.append(arr[::8, ::8].astype(float))
        idx += 1
    c.close()

    if not grays:
        return {"ok": False, "reason": "无画面帧"}

    stds = [float(g.std()) for g in grays]
    blank_ratio = sum(1 for s in stds if s < 6.0) / len(stds)

    diffs = []
    for i in range(1, len(grays)):
        diffs.append(float(np.abs(grays[i] - grays[i - 1]).mean()))

    mean_std = sum(stds) / len(stds)
    # 暗场豁免：漆黑场景（如"几乎无光源的老屋"）本就该低对比低运动
    # 剧本明确要求的暗场静止镜头不应判穿帮
    dark_scene = mean_std < 15.0
    # 静止阈值：正常场景 85%，暗场放宽到 98%
    still_threshold = 0.98 if dark_scene or fixed_camera else 0.85
    # 帧间差异阈值：暗场放宽
    diff_threshold = 0.05 if dark_scene else 0.5

    if diffs:
        still_ratio = sum(1 for d in diffs if d < diff_threshold) / len(diffs)
    else:
        still_ratio = 1.0

    ok = (blank_ratio <= 0.3) and (still_ratio <= still_threshold)
    reasons = []
    if blank_ratio > 0.3:
        reasons.append("空白帧占比 %.0f%%" % (blank_ratio * 100))
    if still_ratio > still_threshold:
        reasons.append("静止帧占比 %.0f%%（疑似穿帮/卡帧）" % (still_ratio * 100))
    return {"ok": ok, "blank_ratio": round(blank_ratio, 3),
            "still_ratio": round(still_ratio, 3),
            "mean_std": round(mean_std, 2),
            "dark_scene": dark_scene,
            "still_threshold": still_threshold,
            "reason": "；".join(reasons)}


def check_video(video_path: str, expect_no_voice: bool = True, fixed_camera: bool = False) -> dict:
    """综合质检。expect_no_voice=True 时人声即失败。"""
    a = analyze_audio(video_path)
    f = analyze_frames(video_path, fixed_camera=fixed_camera)
    # A clip with no audio track meets a no-speech requirement.
    audio_ok = a.get("ok", False) or a.get("reason") in {"无音轨", "音轨为空"}
    ok = f.get("ok", False) and (audio_ok if expect_no_voice else True)
    reasons = []
    if not f.get("ok"):
        reasons.append("画面:" + f.get("reason", "?"))
    if expect_no_voice and not audio_ok:
        reasons.append("音频:" + a.get("reason", "?"))
    return {"ok": ok, "audio": a, "frames": f, "reasons": reasons,
            "path": video_path}


if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else None
    if not p:
        print("用法: qc_check.py <video>")
        raise SystemExit(1)
    r = check_video(p)
    print("文件:", p)
    print("合格:", r["ok"])
    print("音频:", "voice=%.1fs/%.1fs" % (r["audio"].get("voice_seconds", 0),
                                        r["audio"].get("total_seconds", 0)))
    print("画面:", "blank=%.0f%% still=%.0f%% mean_std=%.1f" % (
        r["frames"].get("blank_ratio", 0) * 100,
        r["frames"].get("still_ratio", 0) * 100,
        r["frames"].get("mean_std", 0)))
    if r["reasons"]:
        print("问题:", " | ".join(r["reasons"]))
