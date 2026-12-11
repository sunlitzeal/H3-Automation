# -*- coding: utf-8 -*-
"""ComfyUI 客户端 + 整套循环运行器。"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid

import requests


class ComfyError(RuntimeError):
    pass


class ComfyClient:
    def __init__(self, base: str, cache_dir: str = ""):
        self.base = base.rstrip("/")
        self.client_id = str(uuid.uuid4())
        self.cache_dir = cache_dir
        self._oi_cache: dict | None = None

    # ── object_info ──
    def object_info(self, node_types: list[str] | None = None) -> dict:
        """获取节点定义；node_types 为空则全量（带磁盘缓存）。"""
        if node_types:
            out = {}
            for t in node_types:
                try:
                    r = self._get("/object_info/" + t, timeout=30)
                except requests.HTTPError as error:
                    if error.response is None or error.response.status_code != 404:
                        raise
                    continue  # 前端-only 节点（MarkdownNote 等）无后端定义
                if t in r:
                    out[t] = r[t]
            return out
        cache = os.path.join(self.cache_dir, "object_info_cache.json") if self.cache_dir else ""
        if self._oi_cache:
            return self._oi_cache
        if cache and os.path.isfile(cache):
            age = time.time() - os.path.getmtime(cache)
            if age < 3600:
                with open(cache, encoding="utf-8") as f:
                    self._oi_cache = json.load(f)
                return self._oi_cache
        r = self._get("/object_info", timeout=60)
        self._oi_cache = r
        if cache:
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(r, f, ensure_ascii=False)
        return r

    def refresh_object_info(self):
        self._oi_cache = None
        cache = os.path.join(self.cache_dir, "object_info_cache.json") if self.cache_dir else ""
        if cache and os.path.isfile(cache):
            os.remove(cache)
        return self.object_info()

    # ── 基础 ──
    def _get(self, path: str, timeout=20):
        r = requests.get(self.base + path, timeout=timeout)
        r.raise_for_status()
        return r.json()

    def system_stats(self) -> dict:
        try:
            return self._get("/system_stats")
        except Exception as e:
            return {"error": str(e)}

    def queue_info(self) -> dict:
        try:
            q = self._get("/queue")
            return {"running": len(q.get("queue_running", [])),
                    "pending": len(q.get("queue_pending", []))}
        except Exception as e:
            return {"error": str(e)}

    def interrupt(self):
        try:
            requests.post(self.base + "/interrupt", timeout=10,
                          json={"client_id": self.client_id})
            return True
        except Exception:
            return False

    # ── 上传 ──
    def upload_image(self, filepath: str) -> str:
        """上传图片到 input 根，返回服务器端文件名。"""
        name = os.path.basename(filepath)
        with open(filepath, "rb") as f:
            r = requests.post(
                self.base + "/upload/image",
                files={"image": (name, f)},
                data={"overwrite": "0"},
                timeout=120,
            )
        r.raise_for_status()
        data = r.json()
        return data.get("name", name)

    # ── 提交 ──
    def submit(self, graph: dict, prompt_id: str | None = None) -> str:
        payload = {"prompt": graph, "client_id": self.client_id}
        if prompt_id:
            payload["prompt_id"] = prompt_id
        r = requests.post(self.base + "/prompt", json=payload, timeout=60)
        if r.status_code >= 500:
            r.raise_for_status()
        if r.status_code != 200:
            try:
                err = r.json()
            except Exception:
                err = {"error": {"message": r.text[:500]}}
            msg = self._format_submit_error(err)
            raise ComfyError(msg)
        return r.json()["prompt_id"]

    @staticmethod
    def _format_submit_error(err: dict) -> str:
        e = err.get("error", {})
        lines = ["提交被拒: %s %s" % (e.get("type", ""), e.get("message", ""))]
        for nid, ne in (err.get("node_errors") or {}).items():
            et = ne.get("errors", [])
            for x in et:
                lines.append("节点 %s(%s): %s %s — %s" % (
                    nid, ne.get("node_type", x.get("type", "?")),
                    x.get("details", ""), x.get("message", ""),
                    x.get("extra_info", "") or ""))
        return "\n".join(lines)

    # ── 历史 ──
    def history(self, prompt_id: str) -> dict | None:
        try:
            h = self._get("/history/" + prompt_id, timeout=20)
        except Exception:
            return None
        return h.get(prompt_id)

    def job(self, prompt_id: str):
        """A missing job is conclusive only after successful queue and history reads."""
        queue = self._get("/queue", timeout=5)
        queued = any(
            item[1] == prompt_id
            for key in ("queue_running", "queue_pending")
            for item in queue[key]
        )
        history = self._get("/history/" + prompt_id, timeout=5)
        return queued, history.get(prompt_id)

    @staticmethod
    def collect_videos(hist: dict, graph: dict) -> list[dict]:
        """从 history 收集视频输出，标注 prefix，识别成片。

        ComfyUI 新版 SaveVideo 把 mp4 放在 outputs[node]["images"] 里，
        旧版放在 ["videos"]——两个键都扫。
        """
        outs = []
        for nid, payload in (hist.get("outputs") or {}).items():
            node = graph.get(nid) or {}
            if node.get("class_type") != "SaveVideo":
                continue
            prefix = node.get("inputs", {}).get("filename_prefix", "")
            items = []
            for key in ("videos", "images", "gifs"):
                items.extend(payload.get(key) or [])
            seen = set()
            for v in items:
                fn = v.get("filename")
                if not fn or fn in seen:
                    continue
                seen.add(fn)
                # 只认视频文件
                if not fn.lower().endswith((".mp4", ".webm", ".mkv", ".mov")):
                    continue
                outs.append({
                    "prefix": prefix,
                    "filename": fn,
                    "subfolder": v.get("subfolder", ""),
                    "type": v.get("type", "output"),
                    "final": ("_pre" not in prefix and "_pre_" not in fn),
                })
        return outs


# ────────────────────────── 进度监听 ──────────────────────────

class ProgressListener:
    """websocket /ws 进度监听线程。"""

    def __init__(self, ws_base: str, client_id: str):
        self.ws_base = ws_base
        self.client_id = client_id
        self._cb = None
        self._thread = None
        self._stop = threading.Event()

    def start(self, callback):
        self._cb = callback
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        try:
            from websockets.sync.client import connect
        except ImportError:
            return
        while not self._stop.is_set():
            try:
                with connect("%s/ws?clientId=%s" % (self.ws_base, self.client_id),
                             close_timeout=2) as ws:
                    while not self._stop.is_set():
                        try:
                            raw = ws.recv(timeout=2)
                        except TimeoutError:
                            continue
                        try:
                            self._handle(json.loads(raw))
                        except Exception:
                            pass
            except Exception:
                if self._stop.wait(3):
                    break

    def _handle(self, msg: dict):
        if self._cb:
            try:
                self._cb(msg)
            except Exception:
                pass
