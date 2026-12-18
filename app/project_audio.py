"""One immutable PCM master per upload. Frame ranges always refer to the whole project."""
import hashlib
import os
import re
import tempfile
import wave
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from .workflow import snap_frames
from .workflow_final import snap, split_frames

RATE = 48000
FPS = 24
SPF = RATE // FPS
MAX_BYTES = 128 * 1024 * 1024
MODES = ("source", "reference", "export")
FORMATS = {".mp3": "mp3", ".wav": "wav", ".flac": "flac"}


def wav_writer(path):
    out = wave.open(str(path), "wb")
    out.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
    return out


def normalize(upload, name, destination):
    """Force a local audio demuxer and bound both upload size and decoded length."""
    fmt = FORMATS.get(Path(name).suffix.lower())
    if not fmt:
        raise ValueError("请选择 MP3、WAV 或 FLAC 文件")
    count = 0
    resampler = av.AudioResampler(format="s16", layout="stereo", rate=RATE)
    try:
        with av.open(upload, format=fmt, mode="r") as source, wav_writer(destination) as out:
            if not source.streams.audio:
                raise ValueError("文件中没有音轨")
            def emit(frame):
                nonlocal count
                for part in resampler.resample(frame):
                    count += part.samples
                    if count > RATE * 1800:
                        raise ValueError("音频最长支持 30 分钟")
                    out.writeframesraw(part.to_ndarray().astype("<i2", copy=False).tobytes())
            for frame in source.decode(audio=0):
                emit(frame)
            emit(None)
    except (av.error.FFmpegError, EOFError, IndexError) as exc:
        raise ValueError("无法解码音频，请检查文件格式和内容") from exc
    if not count:
        raise ValueError("音频为空")
    with open(destination, "rb") as f:
        return {"name": name, "samples": count, "duration": count / RATE,
                "key": hashlib.file_digest(f, "sha256").hexdigest()}


def master(root, track):
    if not re.fullmatch("[0-9a-f]{64}", track["key"]):
        raise ValueError("项目音频标识无效")
    return root / ("audio-" + track["key"] + ".wav")


def edit_frames(text):
    """Read the explicit zero-based, end-exclusive H3 cut list, never the generation headers."""
    rows = {}
    column = None
    for line in text.splitlines():
        if line.startswith("【分组"):
            break
        if not line.strip().startswith("|"):
            column = None
            continue
        cells = [s.strip() for s in line.strip().strip("|").split("|")]
        if "成片帧区间" in cells:
            column = cells.index("成片帧区间")
        elif column is not None and cells[0].isdigit():
            match = re.fullmatch(r"\[\s*(\d+)\s*[,，]\s*(\d+)\s*\)", cells[column] if column < len(cells) else "")
            bid = "组" + cells[0].zfill(2)
            if not match or bid in rows:
                raise ValueError(f"{bid} 的成片帧区间缺失、重复或格式错误，应为 [起帧, 结束帧)")
            rows[bid] = tuple(map(int, match.groups()))
    return rows


def plan(root, board, track):
    if not track:
        return None
    if not master(root, track).is_file():
        raise ValueError("音频文件缺失，请重新导入或解除绑定")
    groups = board.get("groups") or [b for b in board.get("blocks", []) if b.get("shots")]
    script = root / "script.md"
    cuts = {}
    if board.get("format") == "h3_markdown" and script.is_file():
        cuts = edit_frames(script.read_text(encoding="utf-8-sig"))
    if cuts and set(cuts) != {b["id"] for b in groups}:
        raise ValueError("成片帧区间与当前分组不一致，请更新分镜")
    cursor = 0
    ranges = {}
    for b in groups:
        bid = b["id"]
        if "frame_count" in b:
            frames = b["frame_count"]
        elif "shots" in b and not board.get("groups"):
            frames = sum(snap_frames(float(x.get("seconds") or 5)) for x in b["shots"])
        else:
            frames = sum(split_frames(snap(b["seconds"])))
        start, end = cuts.get(bid, (cursor, cursor + frames))
        if start != cursor or not 0 < end-start <= frames:
            raise ValueError(f"{bid} 成片区间不连续或超出生成帧数，请检查剪辑表和镜头时长")
        ranges[bid] = {"start": start, "end": end, "frames": frames}
        cursor = end
    if not cursor:
        raise ValueError("项目还没有可用分镜")
    return {**track, "ranges": ranges, "cut_list": bool(cuts), "frames": cursor}


def current(store, pid, board):
    return plan(Path(store.root, pid), board, store.load_json(pid, "audio.json"))


def pcm(reader, first, length):
    reader.setpos(min(first, reader.getnframes()))
    return reader.readframes(length).ljust(4 * length, b"\0")


def attach(timeline, audio, root, bid, input_dir):
    """Attach a real WAV to every segment. Pad handles without stealing the next lyric."""
    if not audio or audio["mode"] == "export":
        return
    slot = audio["ranges"][bid]
    if timeline["frameRate"] != FPS or slot["frames"] != timeline["totalFrames"]:
        raise ValueError("音频分片需要 24 fps 且分组帧数一致，请核对项目设置")
    target = Path(input_dir) / "liucheng_audio"
    target.mkdir(parents=True, exist_ok=True)
    source = audio["mode"] == "source"
    timeline["output"]["audioMode"] = "source" if source else "generate"
    with wave.open(str(master(root, audio)), "rb") as reader:
        for seg in timeline["segments"]:
            first = slot["start"] + seg["start"]
            size = seg["frameCount"]
            keep = max(0, min(size, slot["end"] - first))
            seg["refAudios"] = []
            if not keep or first * SPF >= reader.getnframes():
                if source:
                    seg.update(audioOverride=True, audioMode="mute")
                continue
            name = f"{audio['key']}_{first}_{keep}_{size}.wav"
            path = target / name
            if not path.is_file():
                with tempfile.TemporaryDirectory(dir=target) as tmp:
                    pending = Path(tmp) / name
                    with wav_writer(pending) as out:
                        out.writeframesraw(pcm(reader, first * SPF, keep * SPF))
                        out.writeframesraw(bytes((size - keep) * SPF * 4))
                    os.replace(pending, path)
            seg["refAudios"] = [{"index": 0, "audioFile": f"{target.name}/{name}",
                                 "fileName": name, "type": "input", "subfolder": target.name}]
            seg["prompt"] = with_audio_tag(seg["prompt"])


def with_audio_tag(prompt):
    if re.search(r"<Audio\s+1>", prompt):
        return prompt
    cue = "<Audio 1> guides the timing and rhythm of the performance."
    if prompt.startswith("subject_definitions\n") and "\nretention_analysis\n" in prompt:
        prompt = prompt.replace("subject_definitions\n", "subject_definitions\n" + cue + "\n", 1)
        return prompt.replace("\nretention_analysis\n",
                              "\nretention_analysis\n<Audio 1>: reference - follow its timing.\n", 1).replace(
                              "[reference generation]", "[reference generation + audio reference]", 1)
    return prompt + "\n" + cue


def stitch(paths, destination, root, audio, ids):
    """Stream trimmed frames plus the corresponding master intervals, even for sparse selections."""
    with wave.open(str(master(root, audio)), "rb") as reader, av.open(str(destination), "w") as output:
        video = output.add_stream("libx264", rate=FPS)
        video.pix_fmt = "yuv420p"
        video.options = {"crf": "12", "preset": "medium"}
        sound = output.add_stream("aac", rate=RATE)
        sound.layout = "stereo"
        sound.bit_rate = 192000
        cursor = 0
        for bid, path in zip(ids, paths, strict=True):
            slot = audio["ranges"][bid]
            keep = slot["end"] - slot["start"]
            with av.open(str(path)) as source:
                stream = source.streams.video[0]
                if not cursor:
                    video.width, video.height = stream.width, stream.height
                frames = source.decode(video=0)
                for index in range(keep):
                    frame = next(frames, None)
                    if frame is None:
                        raise ValueError(f"{bid} 只有 {index} 帧，剪辑需要 {keep} 帧")
                    frame = frame.reformat(video.width, video.height, format="yuv420p")
                    frame.pts = cursor
                    frame.time_base = Fraction(1, FPS)
                    for packet in video.encode(frame):
                        output.mux(packet)
                    raw = pcm(reader, (slot["start"] + index) * SPF, SPF)
                    data = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).T.astype(np.float32) / 32768
                    af = av.AudioFrame.from_ndarray(np.ascontiguousarray(data), format="fltp", layout="stereo")
                    af.sample_rate, af.pts, af.time_base = RATE, cursor * SPF, Fraction(1, RATE)
                    for packet in sound.encode(af):
                        output.mux(packet)
                    cursor += 1
        for encoder in (video, sound):
            for packet in encoder.encode():
                output.mux(packet)
