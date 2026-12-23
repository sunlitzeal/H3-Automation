"""Start the configured local ComfyUI when a generation worker needs it."""
import os
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit

import requests


class ComfyWatchdog:
    def __init__(self, root, config):
        self.root = root
        self.launch = config.get("comfyui_autostart") or {}
        self.lock = threading.Lock()
        self.child = None
        self.last_launch = float("-inf")

    def stop_local(self):
        """Stop the ComfyUI process started by this platform."""
        with self.lock:
            child = self.child
            if not child or child.poll() is not None:
                self.child = None
                return {"stopped": False, "reason": "not_owned"}
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                        check=False, capture_output=True,
                    )
                else:
                    child.terminate()
                child.wait(timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    child.kill()
                except OSError:
                    pass
            self.child = None
            return {"stopped": True}

    def start_local(self, base, log):
        url = urlsplit(base)
        if url.hostname not in ("127.0.0.1", "::1", "localhost") or not self.launch.get("command"):
            return
        with self.lock:
            if self.child and self.child.poll() is None:
                return
            now = time.monotonic()
            if now - self.last_launch < 45:
                return
            try:
                with socket.create_connection((url.hostname, url.port or 80), timeout=2):
                    return
            except OSError:
                pass
            self.last_launch = now
            try:
                with open(os.path.join(self.root, "comfyui-recovery.log"), "ab") as output:
                    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
                    env.pop("COMFY_FORCE_FULL_PRECISION_MM", None)
                    self.child = subprocess.Popen(
                        self.launch["command"], cwd=self.launch["cwd"], env=env,
                        stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                log("正在自动启动本机 ComfyUI")
            except OSError as error:
                log("ComfyUI 自动启动失败: " + str(error))

    def wait(self, client, stop, log, delay_first=False):
        offline = delay_first
        if delay_first:
            log("ComfyUI 连接中断，正在等待恢复")
            if stop.wait(5):
                return False
        while not stop.is_set():
            try:
                client._get("/queue", timeout=5)
            except (requests.RequestException, OSError):
                if not offline:
                    log("ComfyUI 连接中断，正在等待恢复")
                    offline = True
                self.start_local(client.base, log)
                stop.wait(5)
            else:
                if offline:
                    log("ComfyUI 已重新连接")
                return True
        return False
