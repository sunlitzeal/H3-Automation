"""Render reference images with the local sunlitzeal MJ workflow (Krea 2 + MJ LoRA stack).

The sunlitzeal portable install ships its own ComfyUI engine (Python + custom nodes +
models). liucheng talks to that engine over HTTP: when it is not running yet, the
engine is started from the install directory and reused afterwards.
"""
from __future__ import annotations

import math
import secrets
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import requests

from .runner import ComfyClient

OUTPUT_NODE = "217"

DEFAULTS = {
    "endpoint": "http://127.0.0.1:8848",
    "megapixels": 2,
    "autostart": True,
    "startup_timeout_seconds": 300,
    "timeout_seconds": 720,
    "engine": {
        "python": r"H:\sunlitzeal\resources\engine\python_embeded\python.exe",
        "cwd": r"H:\sunlitzeal\resources\engine\ComfyUI",
        "models_dir": r"H:\sunlitzeal\resources\engine\ComfyUI\models",
        "output_dir": r"H:\sunlitzeal\output",
        "input_dir": r"H:\sunlitzeal\workspace\comfy-input",
        "user_dir": r"H:\sunlitzeal\data\engines\unified\comfy-user",
        "temp_dir": r"H:\sunlitzeal\workspace\temp",
        "log": r"H:\sunlitzeal\data\liucheng-mj-engine.log",
    },
}

_ENGINE = {"process": None, "log": None, "log_path": ""}
_ENGINE_LOCK = threading.Lock()


def settings(config=None):
    """Merge config.json -> mj_image over the bundled defaults."""
    cfg = dict(DEFAULTS)
    override = (config or {}).get("mj_image") or {}
    engine = dict(DEFAULTS["engine"])
    engine.update(override.get("engine") or {})
    cfg.update({key: value for key, value in override.items() if key != "engine"})
    cfg["engine"] = engine
    cfg["endpoint"] = str(cfg.get("endpoint") or DEFAULTS["endpoint"]).rstrip("/")
    return cfg


def reachable(endpoint, timeout=1.0):
    try:
        response = requests.get(endpoint + "/system_stats", timeout=timeout)
        return response.ok
    except requests.RequestException:
        return False


def available(config=None):
    """Whether the MJ provider can be offered: engine running, or startable from disk."""
    cfg = settings(config)
    if cfg.get("enabled") is False:
        return False
    if reachable(cfg["endpoint"]):
        return True
    if not cfg.get("autostart", True):
        return False
    engine = cfg["engine"]
    return Path(engine["python"]).is_file() and (Path(engine["cwd"]) / "main.py").is_file()


def image_size(ratio, megapixels=2):
    """Portrait / landscape / square dimensions rounded to a multiple of 16 (MJ workflow)."""
    w_unit, h_unit = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1)}.get(ratio, (1, 1))
    # Rounding happens on the shortest side; long side follows the same scale.
    scale = math.sqrt(float(megapixels) * 1_000_000 / (w_unit * h_unit))
    width = int(round(w_unit * scale / 16)) * 16
    height = int(round(h_unit * scale / 16)) * 16
    return max(512, width), max(512, height)


def mj_image_graph(prompt, width, height, seed, output):
    """API graph mirroring sunlitzeal's mj-image workflow (krea2双采 / MJ 风格滤镜)."""
    weights = "1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 2.5, 5.0, 1.1, 4.0, 1.0"
    return {
        "197": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": "qwen3vl_4b_fp8_scaled.safetensors", "type": "krea2", "device": "default"}},
        "198": {"class_type": "EmptyLatentImage", "inputs": {
            "width": width, "height": height, "batch_size": 1}},
        "199": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["197", 0]}},
        "200": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["199", 0]}},
        "201": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
        "202": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": 8, "cfg": 1, "sampler_name": "euler", "scheduler": "simple",
            "denoise": 1, "model": ["211", 0], "positive": ["216", 0], "negative": ["200", 0],
            "latent_image": ["198", 0]}},
        "203": {"class_type": "VAEDecode", "inputs": {"samples": ["202", 0], "vae": ["201", 0]}},
        "206": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "lora_name": "krea2\\cinematic_movie_still_krea2.safetensors", "strength_model": 0.2,
            "model": ["209", 0]}},
        "207": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "lora_name": "krea2\\babegenerator.ink-realism_helper.safetensors", "strength_model": 0.5,
            "model": ["208", 0]}},
        "208": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "lora_name": "krea2\\detail_slider_krea2_loraholic .safetensors", "strength_model": 0.6,
            "model": ["206", 0]}},
        "209": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "lora_name": "krea2\\Krea_2_zidiusArt_Melancholy.safetensors", "strength_model": 0.6,
            "model": ["215", 0]}},
        "210": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "lora_name": "krea2\\krea2-Cc-MJ-影视柔光.safetensors", "strength_model": 0.55,
            "model": ["207", 0]}},
        "211": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "lora_name": "krea2\\krea2-Cc-MJ-风格滤镜.safetensors", "strength_model": 0.6,
            "model": ["210", 0]}},
        "215": {"class_type": "UNETLoader", "inputs": {
            "unet_name": "krea2_turbo_int8_convrot.safetensors", "weight_dtype": "default"}},
        "216": {"class_type": "ConditioningKrea2Rebalance", "inputs": {
            "preset": "balanced", "per_layer_weights": weights, "multiplier": 1,
            "renormalize": True, "conditioning": ["199", 0]}},
        "217": {"class_type": "SaveImage", "inputs": {"filename_prefix": output, "images": ["203", 0]}},
    }


def _log_tail(path, limit=300):
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 4096))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return (lines[-1] if lines else "")[:limit]


def _wait(closing, seconds):
    return closing.wait(seconds) if closing is not None else (time.sleep(seconds) or False)


def ensure_engine(config=None, closing=None):
    """Return when the engine answers on its endpoint, launching it from H:\\sunlitzeal if needed."""
    cfg = settings(config)
    endpoint = cfg["endpoint"]
    if reachable(endpoint):
        return cfg
    if not cfg.get("autostart", True):
        raise RuntimeError("本机 MJ 引擎未启动，请先打开 sunlitzeal 创作台")

    engine = cfg["engine"]
    python_exe, cwd = Path(engine["python"]), Path(engine["cwd"])
    if not python_exe.is_file() or not (cwd / "main.py").is_file():
        raise RuntimeError("未找到 sunlitzeal 引擎，请检查 config.json 中的 mj_image.engine 路径")

    with _ENGINE_LOCK:
        if reachable(endpoint):
            return cfg
        process = _ENGINE["process"]
        if process is None or process.poll() is not None:
            if _ENGINE["log"] is not None:
                try:
                    _ENGINE["log"].close()
                except OSError:
                    pass
            log_path = Path(engine["log"])
            log_path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(log_path, "ab")
            handle.write(("\n=== liucheng 启动 MJ 引擎 %s ===\n" % time.strftime("%Y-%m-%d %H:%M:%S")).encode("utf-8"))
            handle.flush()
            parsed = urlparse(endpoint)
            command = [
                str(python_exe), "main.py",
                "--listen", parsed.hostname or "127.0.0.1",
                "--port", str(parsed.port or 8848),
                "--models-directory", engine["models_dir"],
                "--output-directory", engine["output_dir"],
                "--input-directory", engine["input_dir"],
                "--user-directory", engine["user_dir"],
                "--temp-directory", engine["temp_dir"],
                "--disable-api-nodes",
            ]
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            try:
                process = subprocess.Popen(
                    command, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=handle,
                    stderr=subprocess.STDOUT, creationflags=flags, close_fds=True)
            except OSError as error:
                handle.close()
                raise RuntimeError("本机 MJ 引擎启动失败：%s" % error) from None
            _ENGINE.update(process=process, log=handle, log_path=str(log_path))

    deadline = time.monotonic() + float(cfg.get("startup_timeout_seconds", 300))
    while time.monotonic() < deadline:
        if reachable(endpoint):
            return cfg
        if process.poll() is not None:
            _ENGINE.update(process=None)
            detail = _log_tail(_ENGINE["log_path"])
            raise RuntimeError("本机 MJ 引擎启动失败" + ("：" + detail if detail else ""))
        if _wait(closing, 2):
            raise RuntimeError("平台正在关闭，重启后可以继续配图")
    raise RuntimeError("本机 MJ 引擎启动超时，请查看日志 %s" % _ENGINE["log_path"])


def release_engine(config=None):
    """Unload weights after a batch so the GPU stays available for H3 video runs."""
    endpoint = settings(config)["endpoint"]
    try:
        requests.post(endpoint + "/free", json={"unload_models": True, "free_memory": True}, timeout=5)
    except requests.RequestException:
        pass


def render_mj(config, pipeline, prompt, ratio, job_id, asset, save, closing):
    """Submit one asset to the MJ engine, wait for it and return the PNG bytes."""
    cfg = settings(config)
    client = ComfyClient(cfg["endpoint"])
    ticket = asset.get("mj_task")
    if not ticket:
        ensure_engine(config, closing)
        width, height = image_size(ratio, cfg.get("megapixels", 2))
        graph = mj_image_graph(prompt, width, height, secrets.randbits(50), "liucheng/" + job_id)
        while True:
            queue = client.queue_info()
            if "error" in queue:
                raise RuntimeError("本机 MJ 引擎暂不可达")
            with pipeline._start_lock:
                video_busy = any(thread.is_alive() for thread in tuple(pipeline._threads.values()))
                if not (video_busy or queue["running"] or queue["pending"]):
                    ticket = str(uuid.uuid4())
                    asset["mj_task"] = ticket
                    save()
                    try:
                        confirmed = client.submit(graph, prompt_id=ticket)
                    except RuntimeError:
                        asset.pop("mj_task", None)
                        save()
                        raise
                    if confirmed != ticket:
                        ticket = confirmed
                        asset["mj_task"] = ticket
                        save()
                    break
            if _wait(closing, 3):
                raise RuntimeError("平台正在关闭，重启后可以继续配图")

    deadline = time.monotonic() + float(cfg.get("timeout_seconds", 720))
    while time.monotonic() < deadline:
        try:
            queued, history = client.job(ticket)
        except requests.RequestException:
            if _wait(closing, 3):
                break
            continue
        if history:
            outputs = history.get("outputs", {}).get(OUTPUT_NODE, {})
            images = outputs.get("images", [])
            if not images:
                asset.pop("mj_task", None)
                save()
                raise RuntimeError("本机 MJ 工作流未返回图片，请查看 sunlitzeal 引擎日志")
            item = images[0]
            response = requests.get(client.base + "/view", params={
                key: item[key] for key in ("filename", "subfolder", "type")
            }, timeout=60)
            response.raise_for_status()
            return response.content
        if not queued:
            asset.pop("mj_task", None)
            save()
            raise RuntimeError("本机 MJ 出图任务未找到，可继续配图重新提交")
        if _wait(closing, 2):
            break
    raise RuntimeError("本机 MJ 出图仍在运行，可继续查询原任务")