# -*- coding: utf-8 -*-
"""FastAPI 控制台服务。"""
from __future__ import annotations

import asyncio
import io
import json
import os
import re
import socket
import sys
import time
import subprocess
from contextlib import suppress
from ipaddress import ip_address
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from .aspect import PRESETS
from . import audio_routes, project_audio

from .lan import detect_interface
from .matcher import AssetMatcher, load_global_map, match_storyboard, scan_assets
from .parser_h3 import parse_h3
from .parser_script import parse_script
from .pipeline import Pipeline
from .project import ProjectStore
from .project_media import skill_video_folder, stitched_video
from .runner import ComfyClient
from .script_generation import ScriptJobs, script_router

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG_THUMB_SIZE = (200, 200)


def load_config() -> dict:
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def _apply_slot_overrides(matches: dict, slot_overrides: dict) -> dict:
    """把手动指定的槽位图片写入匹配结果。"""
    if not slot_overrides:
        return matches
    groups = matches.get("groups") or matches.get("blocks") or {}
    for gid, slots in slot_overrides.items():
        target = groups.get(gid)
        if target is None:
            continue
        cur = target.setdefault("slots", {})
        for slot, fn in slots.items():
            cur[str(slot)] = fn
    return matches


def create_app() -> FastAPI:
    config = load_config()
    store = ProjectStore(os.path.join(ROOT, "projects"))
    pipeline = Pipeline(ROOT, store, config)
    client = ComfyClient(config["comfyui_api"], cache_dir=ROOT)
    app = FastAPI(title="剧本流水线")
    script_jobs = ScriptJobs(store, pipeline, config)
    app.include_router(script_router(script_jobs))
    app.state.lan_interface = None
    app.state.lan_bind = None
    app.state.lan_refresh = None

    async def refresh_lan():
        interface = await asyncio.to_thread(detect_interface, app.state.lan_bind)
        if interface != app.state.lan_interface:
            app.state.lan_interface = interface
            if interface:
                print(f"局域网入口 http://{interface.ip}:{app.state.lan_port}/", flush=True)
            else:
                print("局域网网卡暂不可用，等待自动重新识别。", flush=True)

    async def monitor_lan():
        while True:
            await asyncio.sleep(8)
            await refresh_lan()

    @app.on_event("startup")
    async def resume_generation():
        if app.state.lan_bind:
            await refresh_lan()
            app.state.lan_refresh = asyncio.create_task(monitor_lan())
        for project in store.list_projects():
            pid = project["id"]
            if store.load_json(pid, "asset_directory.json"):
                pipeline.sync_clips(pid)
        pipeline.resume_interrupted()
        script_jobs.restore()

    @app.on_event("shutdown")
    async def stop_lan_monitor():
        script_jobs.close()
        if task := app.state.lan_refresh:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    settings_file = Path(ROOT, "lan_access.json")
    access = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.exists() else {}

    @app.middleware("http")
    async def access_policy(req: Request, call_next):
        peer = ip_address(req.client.host) if req.client else None
        local = bool(peer and peer.is_loopback)
        # Only the actual TCP peer and listener are authoritative.
        listener_host = req.scope["server"][0]
        interface = app.state.lan_interface
        hosts = {listener_host}
        if local:
            hosts.add("localhost")
        def denied(message):
            return JSONResponse({"detail": message}, status_code=403)
        lan_peer = (interface and listener_host == str(interface.ip)
                    and peer and peer in interface.network)
        if req.url.hostname not in hosts or not (local or lan_peer):
            return denied("仅允许本机及当前网卡所在的局域网访问")
        req.state.local = local
        route = req.url.path.rstrip("/")
        if not local and access.get("allow_remote") is not True and (
                route.startswith(("/api/assets", "/api/script-generation")) or route in {"/api/trash", "/api/config"}):
            return denied("此操作需要编辑权限")
        write = req.method not in {"GET", "HEAD", "OPTIONS"}
        if write:
            origin = req.headers.get("origin")
            if (origin and origin != str(req.base_url).rstrip("/")) or req.headers.get("sec-fetch-site") == "cross-site":
                return denied("请从工作台页面操作")
            if not local and (access.get("allow_remote") is not True or
                              req.url.path.rstrip("/") in {"/api/access", "/api/config"}):
                return denied("远程只读或此设置仅限本机修改")
        if any(part in {".", ".."} or "\\" in part or ":" in part
               for part in req.url.path.split("/")):
            return denied("路径无效")
        director = req.headers.get("X-Director-Mode")
        if director not in (None, "new", "classic"):
            return JSONResponse({"detail": "导演台类型无效"}, status_code=422)
        req.state.director = director
        if director and route.startswith("/api/projects/"):
            pid = route.split("/")[3]
            if store.project_director(pid) != director:
                return JSONResponse({"detail": "此项目未在当前导演台中建立"}, status_code=404)
        if director and route.startswith("/api/trash/") and route != "/api/trash/empty":
            tid = route.split("/")[3]
            try:
                owner = store.trash_director(tid)
            except (OSError, ValueError):
                owner = None
            if owner != director:
                return JSONResponse({"detail": "此条目不在当前导演台的回收站中"}, status_code=404)
        response = await call_next(req)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/api/access")
    async def access_state(req: Request):
        enabled = access.get("allow_remote") is True
        state = {"local": req.state.local, "allow_remote": enabled,
                 "can_write": req.state.local or enabled, "director_split": True}
        if state["can_write"]:
            state["aspect_presets"] = PRESETS
            state["graceful_stop"] = True
            state["script_generation"] = True
            state["automatic_script_import"] = True
        if req.state.local:
            interface = app.state.lan_interface
            state["lan_url"] = f"http://{interface.ip}:{req.scope['server'][1]}/" if interface else None
        return JSONResponse(state, headers={"Cache-Control":"no-store"})

    @app.put("/api/access")
    async def update_access(req: Request):
        if not req.state.local:
            raise HTTPException(403, "仅本机可修改远程权限")
        body = await req.json()
        if not isinstance(body, dict) or not isinstance(body.get("allow_remote"), bool):
            raise HTTPException(422, "allow_remote 必须为布尔值")
        updated = {**access, "allow_remote": body["allow_remote"]}
        updated.pop("interface", None)
        tmp = settings_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(updated, indent=2), encoding="utf-8")
        tmp.replace(settings_file)
        access.pop("interface", None)
        access.update(updated)
        return await access_state(req)

    # ── 静态 ──
    @app.get("/")
    def index():
        # React 构建产物优先；未构建时回退旧版静态页
        dist_index = os.path.join(ROOT, "web", "dist", "index.html")
        if os.path.isfile(dist_index):
            return FileResponse(dist_index, media_type="text/html; charset=utf-8")
        return FileResponse(os.path.join(ROOT, "web", "index.html"))

    def dist_file(sub: str, path: str):
        # 服务 web/dist 下的构建产物（assets/、vendor/）
        base = Path(os.path.join(ROOT, "web", "dist", sub)).resolve()
        p = (base / path).resolve()
        if not p.is_relative_to(base):
            raise HTTPException(403)
        if not os.path.isfile(p):
            raise HTTPException(404)
        ext = os.path.splitext(p)[1].lower()
        media = {
            ".js": "application/javascript; charset=utf-8",
            ".mjs": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".html": "text/html; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".woff": "font/woff",
            ".woff2": "font/woff2",
        }.get(ext, "application/octet-stream")
        return FileResponse(p, media_type=media)

    @app.get("/assets/{path:path}")
    def assets_static(path: str):
        return dist_file("assets", path)

    @app.get("/vendor/{path:path}")
    def vendor_static(path: str):
        return dist_file("vendor", path)

    @app.get("/web/{path}")
    @app.get("/web/{path:path}")
    def web_static(path: str):
        base = os.path.join(ROOT, "web")
        p = Path(base, path).resolve()
        if not p.is_relative_to(Path(base).resolve()):
            raise HTTPException(403)
        if not os.path.isfile(p):
            raise HTTPException(404)
        # 明确 charset，否则浏览器按 Latin-1 解析，中文全部乱码
        ext = os.path.splitext(p)[1].lower()
        media = {
            ".js": "application/javascript; charset=utf-8",
            ".mjs": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".html": "text/html; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".woff": "font/woff",
            ".woff2": "font/woff2",
        }.get(ext, "application/octet-stream")
        return FileResponse(p, media_type=media)

    # ── 系统状态 ──
    @app.get("/api/comfy")
    def comfy_status():
        return {"stats": client.system_stats(), "queue": client.queue_info()}

    @app.post("/api/comfy/stop")
    def stop_comfy(req: Request):
        if not req.state.local:
            raise HTTPException(403, "关闭 ComfyUI 仅允许在本机操作")
        try:
            queue = client.queue_info() or {}
        except Exception:
            queue = {}
        if queue.get("running") or queue.get("pending"):
            raise HTTPException(409, "ComfyUI 仍有任务运行，请先停止或等待当前任务完成")
        result = pipeline.watchdog.stop_local()
        if result.get("reason") == "not_owned":
            raise HTTPException(409, "当前 ComfyUI 不是由自动化平台启动的")
        return {"ok": True, "message": "ComfyUI 已关闭"}

    @app.post("/api/refresh_object_info")
    def refresh_oi():
        try:
            return {"ok": True, "types": len(client.refresh_object_info())}
        except Exception as e:
            raise HTTPException(500, str(e))

    def directory_binding(value):
        if not isinstance(value, str):
            raise HTTPException(422, "请输入项目主目录的完整路径")
        main = Path(value.strip().strip('"'))
        if not main.is_absolute() or not main.is_dir():
            raise HTTPException(422, "该本机目录不存在")
        categories = ("人物", "场景", "道具")
        for base in (main / "素材", main):
            if any((base / category).is_dir() for category in categories):
                break
        else:
            raise HTTPException(422, "主目录或其「素材」子目录下应有「人物」「场景」「道具」分类文件夹")
        return {"asset_main_dir": str(main.resolve()),
                "asset_roots": [str(base / category) for category in categories]}

    def asset_config(pid):
        if pid is None:
            return config
        if not re.fullmatch(r"[\w-]+", pid) or store.load_json(pid, "storyboard.json") is None:
            raise HTTPException(404, "项目不存在")
        return store.asset_config(pid, config)

    audio_routes.register(app, store, pipeline, asset_config,
                          lambda req: req.state.local or access.get("allow_remote") is True)

    @app.get("/api/config")
    def get_config(req: Request):
        if not req.state.local:
            return {"h3_workflows": dict.fromkeys(config.get("h3_workflows", {})),
                    "h3_default_workflow": config.get("h3_default_workflow")}
        return config

    @app.post("/api/config")
    async def set_config(req: Request):
        body = await req.json()
        updated = dict(config)
        for key in ("comfyui_api", "comfyui_input_dir", "output_dir", "asset_roots"):
            if key in body:
                updated[key] = body[key]
        if "asset_roots" in body:
            updated.pop("asset_main_dir", None)
        if "asset_main_dir" in body:
            updated.update(directory_binding(body["asset_main_dir"]))
        if isinstance(body.get("defaults"), dict):
            updated["defaults"] = {**config.get("defaults", {}), **body["defaults"]}
        path = Path(ROOT, "config.json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        config.update(updated)
        if "asset_main_dir" not in updated:
            config.pop("asset_main_dir", None)
        return {"ok": True}

    @app.post("/api/config/pick-folder")
    def pick_folder(req: Request):
        if not req.state.local:
            raise HTTPException(403, "请在本机选择文件夹")
        initial = config.get("asset_main_dir") or next(iter(config.get("asset_roots", [])), "")
        command = (
            "import sys, tkinter as tk; from tkinter import filedialog; "
            "root=tk.Tk(); root.withdraw(); root.attributes('-topmost', True); "
            "print(filedialog.askdirectory(parent=root, initialdir=sys.argv[1], "
            "title='选择素材主目录', mustexist=True)); root.destroy()"
        )
        try:
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", command, initial], check=True,
                capture_output=True, encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            raise HTTPException(503, "无法打开选择器，请粘贴主目录路径") from exc
        return {"path": result.stdout.strip()}

    # ── 素材 ──
    @app.get("/api/assets")
    def list_assets(pid: str | None = None):
        assets = scan_assets(asset_config(pid).get("asset_roots", []))
        gmap = load_global_map(os.path.join(ROOT, config.get("assets_map", "assets_map.json")))
        return {"assets": [
            {"name": a["name"], "stem": a["stem"], "folder_type": a["folder_type"]}
            for a in assets
        ], "global_map": gmap}

    @app.get("/api/thumb")
    def thumb(file: str, pid: str | None = None, original: bool = False):
        # 在素材根 + input 根中查找
        candidates = []
        library = asset_config(pid)
        for a in scan_assets(library.get("asset_roots", [])):
            if a["name"] == os.path.basename(file):
                candidates.append(a["path"])
        p = os.path.join(config.get("comfyui_input_dir", ""), os.path.basename(file))
        if not library.get("project_assets") and os.path.isfile(p):
            candidates.append(p)
        if not candidates:
            raise HTTPException(404, "file not found")
        src = candidates[0]
        if original:
            suffix = Path(src).suffix.lower()
            media_types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
                           ".webp": "image/webp", ".bmp": "image/bmp"}
            if suffix not in media_types:
                raise HTTPException(415, "不支持预览此图片格式")
            return FileResponse(src, media_type=media_types[suffix], headers={"Cache-Control": "private, no-cache"})
        cache_dir = os.path.join(ROOT, "projects", "_thumbs")
        os.makedirs(cache_dir, exist_ok=True)
        import hashlib
        key = hashlib.md5((src + str(os.path.getmtime(src))).encode()).hexdigest()[:16]
        cache = os.path.join(cache_dir, key + ".jpg")
        if not os.path.isfile(cache):
            from PIL import Image
            with Image.open(src) as im:
                im = im.convert("RGB")
                im.thumbnail(IMG_THUMB_SIZE)
                im.save(cache, "JPEG", quality=80)
        return FileResponse(cache, media_type="image/jpeg")

    # ── 项目 ──
    @app.get("/api/projects")
    def list_projects(req: Request):
        return {"projects": store.list_projects(req.state.director)}

    @app.post("/api/projects")
    async def create_project(req: Request):
        raw = await req.body()
        if not raw:
            raise HTTPException(400, "empty body")
        filename = req.headers.get("X-Filename", "剧本.md")
        from urllib.parse import unquote
        encoded_dir = req.headers.get("X-Asset-Directory")
        if encoded_dir and not req.state.local:
            raise HTTPException(403, "请在工作台本机绑定项目目录")
        if encoded_dir:
            binding = directory_binding(unquote(encoded_dir))
        elif encoded_dir is not None:
            binding = {"asset_main_dir": None, "asset_roots": []}
        else:
            binding = None  # Older import clients use the configured default library.
        filename = unquote(filename)
        filename = re.sub(r'[\\/:*?"<>|]', "_", filename)
        if not os.path.splitext(filename)[1]:
            filename += ".txt"
        incoming = os.path.join(ROOT, "projects", "_incoming", req.state.director or "classic")
        os.makedirs(incoming, exist_ok=True)
        tmp = os.path.join(incoming, filename)
        with open(tmp, "wb") as f:
            f.write(raw)

        # 剧本 → 镜头分析（不写提示词，只做结构分析）
        from .analyzer import analyze_script
        text_head = ""
        try:
            from .analyzer import _read
            text_head, _ = _read(tmp)
        except Exception:
            pass

        analysis = None
        if not re.search(r"^## 组[0-9A-Z]+ .*?｜[0-9.]+", text_head or "", re.M):
            # 原始剧本（非成品分镜表）→ 走镜头分析
            try:
                analysis = analyze_script(
                    tmp, (config.get("analysis") or {}))
            except Exception as e:
                analysis = {"error": str(e)}

        try:
            proj = store.create(tmp, parse_script, binding, director=req.state.director or "classic")
        except Exception as e:
            raise HTTPException(400, "解析失败: %s" % e)
        pid = proj["id"]

        # 分析结果落盘 + 自动关联素材
        if analysis and not analysis.get("error"):
            from .matcher import scan_assets, load_global_map
            from .shot_matcher import match_shot_images, summarize

            assets = scan_assets(asset_config(pid).get("asset_roots", []))
            gmap = load_global_map(
                os.path.join(ROOT, config.get("assets_map", "assets_map.json")))
            shots = match_shot_images(
                analysis["shots"], assets, gmap,
                float((config.get("defaults") or {}).get("min_match_score", 45)),
                int((config.get("defaults") or {}).get("max_ref_images", 9)))
            analysis["shots"] = shots
            analysis["summary"] = summarize(shots)
            store.save_json(pid, "analysis.json", analysis)

        matcher = AssetMatcher(asset_config(pid), os.path.join(store.root, pid))
        matches = match_storyboard(proj["storyboard"], matcher)
        store.save_json(pid, "matches_result.json", matches)
        return {"id": pid, "storyboard": proj["storyboard"],
                "matches": matches, "analysis": analysis}

    # ── 剧本分析 ──
    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str, purge_videos: int = 1):
        """删除项目 → 移入回收站。

        purge_videos=1 时，同时把该项目生成的所有视频文件移入回收站。
        """
        sb = store.load_json(pid, "storyboard.json")
        if sb is None:
            raise HTTPException(404, "项目不存在")
        try:
            with pipeline._start_lock:
                if pipeline.is_running(pid) or store.get_state(pid).get("run_checkpoint"):
                    raise HTTPException(409, "本项目正在生成或等待恢复，请先结束本轮")
                info = store.trash_project(pid, purge_videos=bool(purge_videos))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(500, "删除失败: %s" % e)
        return {"ok": True, **info}

    @app.get("/api/trash")
    def list_trash(req: Request):
        return {"items": store.list_trash(req.state.director)}

    @app.get("/api/projects/{pid}/analysis")
    def get_analysis(pid: str):
        a = store.load_json(pid, "analysis.json")
        if a is None:
            raise HTTPException(404, "该项目没有分析结果（可能是成品分镜表）")
        return a

    @app.post("/api/projects/{pid}/analysis/rematch")
    async def rematch_analysis(pid: str, req: Request):
        a = store.load_json(pid, "analysis.json")
        if a is None:
            raise HTTPException(404, "无分析结果")
        body = {}
        try:
            body = await req.json()
        except Exception:
            pass
        from .matcher import scan_assets, load_global_map
        from .shot_matcher import match_shot_images, summarize
        assets = scan_assets(asset_config(pid).get("asset_roots", []))
        gmap = load_global_map(
            os.path.join(ROOT, config.get("assets_map", "assets_map.json")))
        min_score = float(body.get("min_score",
                                   (config.get("defaults") or {}).get(
                                       "min_match_score", 45)))
        max_img = int(body.get("max_images",
                               (config.get("defaults") or {}).get(
                                   "max_ref_images", 9)))
        a["shots"] = match_shot_images(a["shots"], assets, gmap,
                                       min_score, max_img)
        a["summary"] = summarize(a["shots"])
        store.save_json(pid, "analysis.json", a)
        return {"summary": a["summary"], "shots": a["shots"]}

    @app.post("/api/trash/{tid}/restore")
    def restore_trash(tid: str):
        try:
            return {"ok": True, **store.restore_trash(tid)}
        except Exception as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/trash/{tid}")
    def purge_trash(tid: str):
        """永久删除回收站条目（含其视频文件）。"""
        try:
            return {"ok": True, **store.purge_trash(tid)}
        except Exception as e:
            raise HTTPException(400, str(e))

    @app.post("/api/trash/empty")
    def empty_trash(req: Request):
        result = store.empty_trash(req.state.director)
        return {"ok": not result["failed"], **result}

    @app.get("/api/assets/list")
    def assets_list(pid: str | None = None):
        """全部素材（供前端图形化选择）。"""
        assets = scan_assets(asset_config(pid).get("asset_roots", []))
        return {"assets": [{
            "name": a["name"], "stem": a["stem"],
            "folder_type": a["folder_type"], "path": a["path"],
        } for a in assets]}

    @app.get("/api/projects/{pid}")
    def get_project(pid: str, req: Request):
        sb = store.load_json(pid, "storyboard.json")
        if sb is None:
            raise HTTPException(404, "project not found")
        state = store.get_state(pid)
        checkpoint = state.pop("run_checkpoint", None) or {}
        return {
            "id": pid, "storyboard": sb,
            "audio": audio_routes.audio_status(store, pid, sb)
                     if req.state.local or access.get("allow_remote") is True else None,
            "asset_directory": (store.load_json(pid, "asset_directory.json", {}).get("asset_main_dir")
                                if req.state.local else None),
            "asset_revision": store.asset_revision(pid),
            "matches": store.load_json(pid, "matches_result.json", {"blocks": {}}),
            "state": state,
            "running": pipeline.is_running(pid),
            "stop_requested": bool(checkpoint.get("stop_after")),
        }

    @app.put("/api/projects/{pid}/storyboard")
    async def update_storyboard(pid: str, req: Request):
        raw = await req.body()
        current = store.load_json(pid, "storyboard.json")
        if current is None:
            raise HTTPException(404, "项目不存在")
        if pipeline.is_running(pid):
            raise HTTPException(409, "本项目正在生成，请等本轮完成后更新分镜")
        if current.get("format") != "h3_markdown":
            raise HTTPException(400, "此入口支持 H3 分镜 Markdown 项目")
        old_matches = (store.load_json(pid, "matches_result.json") or {}).get("groups", {})
        try:
            source = Path(current.get("source") or "分镜.md").name
            updated = parse_h3(raw.decode("utf-8-sig"), source)
        except (UnicodeError, ValueError) as error:
            raise HTTPException(400, "新版分镜解析失败：%s" % error)
        if not updated or not updated.get("groups"):
            raise HTTPException(400, "请选择包含完整 H3 分组的 Markdown 文件")
        updated["title"] = current["title"]

        matcher = AssetMatcher(asset_config(pid), os.path.join(store.root, pid))
        matches = match_storyboard(updated, matcher)
        previous_groups = {group["id"]: group for group in current["groups"]}
        old_overrides = store.load_json(pid, "slot_overrides.json") or {}
        available = {asset["name"] for asset in matcher.assets}
        overrides = {}
        changed, retained = [], []
        prior_ids = {
            group["id"]: previous["id"]
            for previous, group in zip(current["groups"], current["groups"][1:])
        }
        prior = None
        render_fields = ("prompt", "frame_count", "images", "continuity")
        for group in updated["groups"]:
            bid = group["id"]
            old_group = previous_groups.get(bid, {})
            old_labels = {str(img["slot"]): img["name"] for img in old_group.get("images", [])}
            manual = {
                slot: name for slot, name in old_overrides.get(bid, {}).items()
                if name in available and any(
                    str(img["slot"]) == slot and img["name"] == old_labels.get(slot)
                    for img in group["images"]
                )
            }
            matched = matches["groups"][bid]
            if manual:
                overrides[bid] = manual
                matched["slots"].update(manual)
                matched["misses"] = [
                    img["name"] for img in group["images"] if str(img["slot"]) not in matched["slots"]
                ]
            uses_previous = group["continuity"] and "1" not in manual
            if (any(group[field] != old_group.get(field) for field in render_fields)
                    or matched["slots"] != old_matches.get(bid, {}).get("slots", {})
                    or (uses_previous and (prior != prior_ids.get(bid) or prior in changed))):
                changed.append(bid)
            else:
                retained.append(bid)
            prior = bid

        state = store.get_state(pid)
        blocks = state.get("blocks", {})
        removed = [bid for bid in previous_groups if bid not in matches["groups"]]
        archived = {bid: blocks[bid] for bid in [*changed, *removed] if blocks.get(bid)}
        if archived:
            state.setdefault("previous_block_results", []).append({
                "time": time.time(), "blocks": archived,
            })
        state["blocks"] = {bid: blocks[bid] for bid in retained if bid in blocks}
        if changed or removed:
            state.update(
                status="idle" if changed else state["status"], current_block=None, error=None,
            )
        log = state.setdefault("log", [])
        log.append("[%s] 更新分镜：保留 %d 组，%d 组待生成，移除 %d 组。" % (
            time.strftime("%H:%M:%S"), len(retained), len(changed), len(removed),
        ))
        state["log"] = log[-400:]
        store.replace_storyboard(
            pid, raw, storyboard=updated, matches_result=matches, slot_overrides=overrides, state=state,
        )
        pipeline.sync_clips(pid)
        return {
            "regenerate": changed,
            "retained": [bid for bid in retained if state["blocks"].get(bid, {}).get("final")],
            "removed": removed,
        }

    @app.put("/api/projects/{pid}/asset-directory")
    async def bind_directory(pid: str, req: Request):
        if not req.state.local:
            raise HTTPException(403, "请在工作台本机绑定项目目录")
        asset_config(pid)
        binding = directory_binding((await req.json()).get("asset_main_dir"))
        if pipeline.is_running(pid):
            raise HTTPException(409, "本剧本正在生成，请在本轮结束后更换素材目录")
        matcher = AssetMatcher({**config, **binding}, os.path.join(store.root, pid))
        available = {a["name"] for a in matcher.assets}
        overrides = store.load_json(pid, "slot_overrides.json", {})
        overrides = {gid: {slot: name for slot, name in slots.items() if name in available}
                     for gid, slots in overrides.items()}
        matched = match_storyboard(store.load_json(pid, "storyboard.json"), matcher)
        _apply_slot_overrides(matched, overrides)
        analysis = store.load_json(pid, "analysis.json")
        if analysis and "shots" in analysis:
            from .shot_matcher import match_shot_images, summarize
            defaults = config.get("defaults", {})
            shots = match_shot_images(analysis["shots"], matcher.assets, matcher.global_map,
                                      float(defaults.get("min_match_score", 45)),
                                      int(defaults.get("max_ref_images", 9)))
            analysis.update(shots=shots, summary=summarize(shots))
        store.save_json(pid, "asset_directory.json", binding)
        store.save_json(pid, "slot_overrides.json", overrides)
        store.save_json(pid, "matches_result.json", matched)
        if analysis:
            store.save_json(pid, "analysis.json", analysis)
        pipeline.sync_clips(pid)
        return {"asset_directory": binding["asset_main_dir"]}

    @app.post("/api/projects/{pid}/rematch")
    def rematch(pid: str):
        sb = store.load_json(pid, "storyboard.json")
        if sb is None:
            raise HTTPException(404)
        matcher = AssetMatcher(asset_config(pid), os.path.join(store.root, pid))
        matches = match_storyboard(sb, matcher)
        _apply_slot_overrides(matches, store.load_json(pid, "slot_overrides.json", {}))
        store.save_json(pid, "matches_result.json", matches)
        return {"matches": matches}

    @app.post("/api/projects/{pid}/override")
    async def set_override(pid: str, req: Request):
        body = await req.json()
        name, file = body.get("name"), body.get("file")
        if not name:
            raise HTTPException(400, "name required")
        m = store.load_json(pid, "matches.json", {"overrides": {}})
        ov = m.get("overrides") or {}
        if file:
            ov[name] = file
        else:
            ov.pop(name, None)
        store.save_json(pid, "matches.json", {"overrides": ov})
        sb = store.load_json(pid, "storyboard.json")
        matcher = AssetMatcher(asset_config(pid), os.path.join(store.root, pid))
        matches = match_storyboard(sb, matcher)
        store.save_json(pid, "matches_result.json", matches)
        return {"matches": matches}

    @app.post("/api/projects/{pid}/slot")
    async def set_slot(pid: str, req: Request):
        """按「组 + 槽位」直接指定图片文件（覆盖自动匹配）。

        body: {group: "组04A", slot: 1, file: "xxx.jpg" | null}
        """
        body = await req.json()
        gid = body.get("group")
        slot = body.get("slot")
        file = body.get("file")
        if not gid or slot is None:
            raise HTTPException(400, "group 和 slot 必填")
        slot = int(slot)

        # slot_overrides.json: { "组04A": {"1": "文件名.jpg"} }
        so = store.load_json(pid, "slot_overrides.json", {}) or {}
        g = so.setdefault(gid, {})
        if file:
            g[str(slot)] = file
        else:
            g.pop(str(slot), None)
        if not g:
            so.pop(gid, None)
        store.save_json(pid, "slot_overrides.json", so)

        # 重算匹配并应用槽位覆盖
        sb = store.load_json(pid, "storyboard.json")
        matcher = AssetMatcher(asset_config(pid), os.path.join(store.root, pid))
        matches = match_storyboard(sb, matcher)
        _apply_slot_overrides(matches, so)
        store.save_json(pid, "matches_result.json", matches)
        return {"ok": True, "matches": matches}

    @app.get("/api/projects/{pid}/slot_overrides")
    def get_slot_overrides(pid: str):
        return store.load_json(pid, "slot_overrides.json", {}) or {}

    @app.get("/api/assets/all")
    def assets_all(pid: str | None = None):
        """全部素材（供图片选择器，带类型分组）。"""
        assets = scan_assets(asset_config(pid).get("asset_roots", []))
        seen = set()
        out = []
        for a in assets:
            if a["name"] in seen:
                continue
            seen.add(a["name"])
            out.append({
                "name": a["name"],
                "stem": a["stem"],
                "folder_type": a.get("folder_type", "其他"),
            })
        order = {"人物": 0, "场景": 1, "道具": 2, "其他": 3}
        out.sort(key=lambda x: (order.get(x["folder_type"], 9), x["name"]))
        return {"assets": out}

    @app.post("/api/projects/{pid}/run")
    async def run_project(pid: str, req: Request):
        body = {}
        try:
            body = await req.json()
        except Exception:
            pass
        if store.load_json(pid, "storyboard.json") is None:
            raise HTTPException(404)
        if pipeline.is_running(pid):
            raise HTTPException(409, "已在运行")
        if script_jobs.is_preparing(pid):
            raise HTTPException(409, "正在自动生成并挂载素材，请等待本轮出图完成")
        try:
            project_audio.current(store, pid, store.load_json(pid, "storyboard.json"))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        aspect = body.get("aspect_ratio", "")
        if not isinstance(aspect, str) or (aspect and aspect not in PRESETS):
            raise HTTPException(422, "请选择支持的视频画幅")
        ok = pipeline.start(
            pid,
            only_blocks=body.get("blocks"),
            force=bool(body.get("force")),
            dry_run=bool(body.get("dry_run")),
            overrides=body,
        )
        if not ok:
            raise HTTPException(409, "启动失败")
        return {"ok": True}

    @app.post("/api/projects/{pid}/stop")
    def stop_project(pid: str):
        return {"ok": pipeline.stop(pid)}

    @app.patch("/api/projects/{pid}/segments/{bid}/duration")
    async def set_segment_duration(pid: str, bid: str, req: Request):
        body = await req.json()
        seconds = body.get("seconds") if isinstance(body, dict) else None
        if type(seconds) not in (int, float) or not 0 < seconds <= 15:
            raise HTTPException(422, "请输入大于 0 且不超过 15 的秒数")
        frames = max(5, 5 + ((round(seconds * 24) - 5 + 16) // 17) * 17)
        with pipeline._start_lock, store._lock(pid):
            storyboard = store.load_json(pid, "storyboard.json")
            if storyboard is None:
                raise HTTPException(404, "项目不存在")
            if pipeline.is_running(pid) or store.get_state(pid, strict=True).get("run_checkpoint"):
                raise HTTPException(409, "请在本轮生成结束后修改时长")
            if storyboard.get("format") != "h3_markdown":
                raise HTTPException(422, "单镜时长编辑仅适用于 H3 分镜")
            group = next((g for g in storyboard["groups"] if g["id"] == bid), None)
            if group is None:
                raise HTTPException(404, "镜头不存在")
            group.update(frame_count=frames, seconds=frames / 24)
            storyboard["total_seconds"] = sum(g["seconds"] for g in storyboard["groups"])
            store.save_json(pid, "storyboard.json", storyboard)
            store.log(pid, f"块 {bid} 的生成时长已设为 {frames / 24:.2f} 秒（{frames} 帧）")
        return {"seconds": frames / 24, "frame_count": frames}

    @app.post("/api/projects/{pid}/stitch")
    async def stitch_project(pid: str, req: Request):
        body = {}
        try:
            body = await req.json()
        except Exception:
            pass
        try:
            out_path = await asyncio.to_thread(pipeline.stitch, pid, body.get("blocks"))
            # 记录合成历史
            hist = store.load_json(pid, "stitch_history.json", []) or []
            import time as _t
            import os as _os
            hist.insert(0, {
                "path": out_path,
                "filename": _os.path.basename(out_path),
                "blocks": body.get("blocks") or [],
                "count": len(body.get("blocks") or []),
                "time": _t.time(),
                "time_str": _t.strftime("%Y-%m-%d %H:%M:%S"),
                "size": _os.path.getsize(out_path) if _os.path.isfile(out_path) else 0,
            })
            store.save_json(pid, "stitch_history.json", hist[:20])
            return {"ok": True, "path": out_path,
                    "filename": _os.path.basename(out_path)}
        except Exception as e:
            raise HTTPException(400, str(e))

    @app.get("/api/projects/{pid}/stitch_history")
    def stitch_history(pid: str):
        hist = store.load_json(pid, "stitch_history.json", []) or []
        return {"items": [h for h in hist if resolve_stitched_video(pid, h)]}

    def resolve_stitched_video(pid, record):
        folder = skill_video_folder(store.load_json(pid, "asset_directory.json") or {},
                                    store.load_json(pid, "storyboard.json") or {}, "成品")
        return stitched_video(config.get("output_dir"), record, folder)

    @app.get("/api/final_video")
    def final_video(pid: str, filename: str = ""):
        """播放/下载合成成片（限制在项目合成历史内）。"""
        hist = store.load_json(pid, "stitch_history.json", []) or []
        record = next((h for h in hist if filename and h.get("filename") == filename), None)
        if record is None:
            raise HTTPException(404, "成片不存在或不在合成历史中")
        p = resolve_stitched_video(pid, record)
        if p is None:
            raise HTTPException(404, "文件不存在")
        return FileResponse(p, media_type="video/mp4")

    @app.get("/api/projects/{pid}/segments")
    def project_segments(pid: str):
        """按「视频 → 镜头」两级返回，供前端图形化展示。"""
        sb = store.load_json(pid, "storyboard.json") or {}
        st = store.get_state(pid)
        blocks_state = st.get("blocks") or {}
        matches = store.load_json(pid, "matches_result.json", {}) or {}
        m_groups = matches.get("groups") or matches.get("blocks") or {}

        out = []
        for g in (sb.get("groups") or sb.get("blocks") or []):
            bid = g.get("id")
            title = g.get("title") or ""
            # 从 "视频03·镜头2（抓听筒+口播）" 解析出视频号与镜头号
            mv = re.match(r"视频\s*(\d+)\s*[·.]?\s*(镜头\s*([\d+]+))?", title)
            video_no = int(mv.group(1)) if mv else 0
            shot_part = (mv.group(2) or "") if mv else ""
            shot_nos = re.findall(r"\d+", shot_part)
            # 括号里的描述
            desc = ""
            md = re.search(r"[（(]([^）)]*)[）)]", title)
            if md:
                desc = md.group(1)
            if sb.get("format") == "h3_markdown":
                video_no = int(bid.removeprefix("组"))
                shot_nos = ["1"]
                desc = title

            b = blocks_state.get(bid) or {}
            outs = b.get("outputs") or []
            final = b.get("final")
            qc = b.get("qc") or {}

            # 分组中间产物
            segs = []
            for o in outs:
                fn = o.get("filename", "")
                prefix = o.get("prefix", "")
                if "_pre_face" in prefix or "_pre_face" in fn:
                    kind = "pre_face"
                elif "_pre" in prefix or "_pre" in fn:
                    kind = "pre"
                else:
                    kind = "final"
                segs.append({"kind": kind, "filename": fn,
                             "subfolder": o.get("subfolder", "")})

            # 挂图 + 匹配到的实际文件
            imgs = []
            mr = m_groups.get(bid) or {}
            slots = mr.get("slots") or {}
            for im in (g.get("images") or []):
                slot = im.get("slot")
                name = im.get("name")
                imgs.append({
                    "slot": slot,
                    "name": name,
                    "file": slots.get(str(slot)) or slots.get(slot),
                })

            # 提示词全文（final_v3 用 prompt 字段；旧格式从 shots 拼）
            prompt_text = g.get("prompt") or ""
            if not prompt_text and g.get("shots"):
                buf = []
                for sh in g["shots"]:
                    fields = sh.get("fields") or {}
                    buf.append("[镜头%s %s-%ss %s]" % (
                        sh.get("no", "?"), sh.get("start", "?"),
                        sh.get("end", "?"), sh.get("size") or ""))
                    for k, v in fields.items():
                        if v:
                            buf.append("%s：%s" % (k, v))
                    buf.append("")
                prompt_text = "\n".join(buf).strip()
            if not prompt_text and g.get("raw_text"):
                prompt_text = g["raw_text"]

            out.append({
                "id": bid,
                "title": title,
                "prompt": prompt_text,
                "negative": g.get("negative_text") or "",
                "video_no": video_no,
                "shot_nos": shot_nos,
                "desc": desc,
                "seconds": g.get("seconds"),
                "frame_count": g.get("frame_count") if sb.get("format") == "h3_markdown" else None,
                "continuity": g.get("continuity"),
                "images": imgs,
                "status": b.get("status", "pending"),
                "prompt_id": b.get("prompt_id"),
                "progress": b.get("progress"),
                "finished_at": b.get("finished"),
                "final": final,
                "segments": segs,
                "qc": {
                    "ok": qc.get("ok"),
                    "voice": ((qc.get("audio") or {}).get("voice_seconds")
                              if not (qc.get("dialogue") or {}).get("source") else None),
                    "speech": (qc.get("dialogue") or {}).get("note"),
                    "review": bool(qc.get("review")),
                    "total": (qc.get("audio") or {}).get("total_seconds"),
                    "blank": (qc.get("frames") or {}).get("blank_ratio"),
                    "still": (qc.get("frames") or {}).get("still_ratio"),
                    "reasons": qc.get("reasons") or [],
                } if qc else None,
                "error": b.get("error"),
            })

        # 按视频号聚合
        videos = {}
        for x in out:
            vn = x["video_no"]
            videos.setdefault(vn, {
                "video_no": vn,
                "shots": [],
                "total_seconds": 0.0,
            })
            videos[vn]["shots"].append(x)
            videos[vn]["total_seconds"] = round(
                videos[vn]["total_seconds"] + (x.get("seconds") or 0), 1)

        vlist = [videos[k] for k in sorted(videos.keys())]
        for v in vlist:
            v["shot_count"] = len(v["shots"])
            v["done_count"] = sum(
                1 for s in v["shots"] if s["status"] in ("done", "qc_failed"))

        return {"groups": out, "videos": vlist,
                "order": [x["id"] for x in out]}

    # ── 输出视频播放 ──
    @app.get("/api/video")
    def video(subfolder: str = "", filename: str = ""):
        out_dir = config.get("output_dir", "")
        p = os.path.normpath(os.path.join(out_dir, subfolder, os.path.basename(filename)))
        if not Path(p).resolve().is_relative_to(Path(out_dir).resolve()) or not os.path.isfile(p):
            raise HTTPException(404, "video not found")
        return FileResponse(p, media_type="video/mp4")

    @app.get("/api/video_thumb")
    def video_thumb(subfolder: str = "", filename: str = "", t: float = 1.0):
        """从视频抽帧生成缩略图（带磁盘缓存）。"""
        out_dir = config.get("output_dir", "")
        p = os.path.normpath(os.path.join(out_dir, subfolder, os.path.basename(filename)))
        if not Path(p).resolve().is_relative_to(Path(out_dir).resolve()) or not os.path.isfile(p):
            raise HTTPException(404, "video not found")
        cache_dir = os.path.join(ROOT, "projects", "_thumbs")
        os.makedirs(cache_dir, exist_ok=True)
        import hashlib
        key = hashlib.md5(
            (p + str(os.path.getmtime(p)) + str(t)).encode()).hexdigest()[:16]
        cache = os.path.join(cache_dir, key + ".jpg")
        if not os.path.isfile(cache):
            try:
                import av
                c = av.open(p)
                v = c.streams.video[0]
                c.seek(int(t * 1e6), stream=v)
                frame = None
                for f in c.decode(video=0):
                    frame = f
                    break
                c.close()
                if frame is None:
                    raise HTTPException(500, "无法抽帧")
                img = frame.to_image()
                img.thumbnail((320, 320))
                img.convert("RGB").save(cache, "JPEG", quality=80)
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(500, "抽帧失败: %s" % e)
        return FileResponse(cache, media_type="image/jpeg")

    return app


app = create_app()


def serve(host: str | None = None, port: int = 8787):
    import uvicorn
    bind_host = host or ("0.0.0.0" if os.name == "nt" else "127.0.0.1")
    app.state.lan_bind = None if bind_host in ("127.0.0.1", "localhost", "::1") else bind_host
    if host and ":" in host:
        app.state.lan_bind = None
        uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=False)
        return
    # The wildcard listener survives DHCP changes. HTTP authorization uses the
    # connection's actual destination and the currently detected LAN subnet.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((bind_host, port))
        app.state.lan_port = sock.getsockname()[1]
        if bind_host in ("0.0.0.0", "127.0.0.1", "localhost"):
            print(f"本机入口 http://127.0.0.1:{app.state.lan_port}/", flush=True)
        uvicorn.Server(uvicorn.Config(app, proxy_headers=False, log_level="warning")).run(sockets=[sock])
