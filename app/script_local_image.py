"""Render one reference image through the existing ComfyUI service."""
import secrets
import time
import uuid

import requests

from .runner import ComfyClient


def local_image_graph(prompt, ratio, output):
    width, height = {"16:9": (1024, 576), "9:16": (576, 1024), "1:1": (768, 768)}[ratio]
    return {
        "1": {"class_type": "UNETLoader", "inputs": {
            "unet_name": "z_image_turbo_bf16.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_4b.safetensors", "type": "lumina2"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
            "seed": secrets.randbits(63), "steps": 8, "cfg": 1, "sampler_name": "res_multistep",
            "scheduler": "simple", "denoise": 1}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": output}},
    }


def render_local(config, pipeline, prompt, ratio, job_id, asset, save, closing):
    client = ComfyClient(config["comfyui_api"])
    ticket = asset.get("local_task")
    if not ticket:
        graph = local_image_graph(prompt, ratio, "script_assets/" + job_id)
        while True:
            queue = client.queue_info()
            if "error" in queue:
                raise RuntimeError("本机 ComfyUI 暂不可达")
            with pipeline._start_lock:
                video_busy = any(thread.is_alive() for thread in tuple(pipeline._threads.values()))
                if not (video_busy or queue["running"] or queue["pending"]):
                    ticket = str(uuid.uuid4())
                    asset["local_task"] = ticket
                    save()
                    try:
                        confirmed = client.submit(graph, prompt_id=ticket)
                    except RuntimeError:
                        asset.pop("local_task", None)
                        save()
                        raise
                    if confirmed != ticket:
                        ticket = confirmed
                        asset["local_task"] = ticket
                        save()
                    break
            if closing.wait(3):
                raise RuntimeError("平台正在关闭，重启后可以继续配图")

    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        try:
            queued, history = client.job(ticket)
        except requests.RequestException:
            if closing.wait(3):
                break
            continue
        if history:
            images = history.get("outputs", {}).get("10", {}).get("images", [])
            if not images:
                asset.pop("local_task", None)
                save()
                raise RuntimeError("本机 Z-Image 工作流未返回图片，请检查 ComfyUI 运行日志")
            item = images[0]
            response = requests.get(client.base + "/view", params={
                key: item[key] for key in ("filename", "subfolder", "type")
            }, timeout=30)
            response.raise_for_status()
            return response.content
        if not queued:
            asset.pop("local_task", None)
            save()
            raise RuntimeError("本机出图任务未找到，可继续配图重新提交")
        if closing.wait(2):
            break
    raise RuntimeError("本机出图仍在运行，可继续查询原任务")
