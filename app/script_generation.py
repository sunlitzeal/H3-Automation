"""Background screenplay import and asset revisions, separate from video runs."""
from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import re
import shutil
from threading import Event, RLock
import time
from typing import Literal
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from PIL import Image, ImageOps

from .matcher import AssetMatcher, match_storyboard, scan_assets
from .parser_h3 import parse_h3
from .parser_script import read_script_text
from .project import ProjectStore
from .script_local_image import render_local
from .script_mj_image import release_engine as release_mj_engine, render_mj
from .script_plan import KINDS, existing_h3, plan_document
from .script_providers import FlowBridge, FlowJobFailed, FlowNotReady, api_image, options, plan_script

ACTIVE = {"queued", "planning", "generating"}
MAX_SCRIPT = 8 * 1024 * 1024
MAX_IMAGE = 32 * 1024 * 1024
FORMATS = {".md", ".txt", ".docx"}


class ScriptJobs:
    def __init__(self, store, pipeline, config):
        self.store, self.pipeline, self.config = store, pipeline, config
        self.directory = Path(store.root) / "_script_generation"
        self.directory.mkdir(exist_ok=True)
        self.records = ProjectStore(str(self.directory))
        self.lock = RLock()
        self.closing = Event()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="script-assets")
        self.flow = None

    def get(self, job):
        if not re.fullmatch(r"[a-f0-9]{16}", job):
            raise HTTPException(404, "任务不存在")
        record = self.records.load_json(job, "job.json")
        if not record:
            raise HTTPException(404, "任务不存在")
        return record

    def save(self, record):
        self.records.save_json(record["id"], "job.json", record)

    def public(self, record):
        result = dict(record)
        result["assets"] = [{k: v for k, v in asset.items() if k not in {"flow_task", "local_task", "mj_task"}}
                            for asset in record["assets"]]
        return result

    def list(self, entry=None, summary=False):
        records = (job for file in self.directory.glob("*/job.json")
                   if (job := self.records.load_json(file.parent.name, "job.json"))
                   and (entry is None or job.get("entry", "studio") == entry))
        show = self.summary if summary else self.public
        return [show(job) for job in sorted(records, key=lambda job: job["created"], reverse=True)]

    def summary(self, job):
        assets = job["assets"]
        fields = ("id", "title", "created", "project_id", "status", "error", "provider", "notice")
        return {**{key: job.get(key) for key in fields},
                "total": len(assets), "mounted": sum(bool(asset["active"]) for asset in assets),
                "illustrative": sum(bool(asset.get("illustrative_active")) for asset in assets),
                "current_asset": next((asset["name"] for asset in assets if asset["state"] == "generating"), None)}

    def is_preparing(self, pid):
        link = self.store.load_json(pid, "automatic_import.json", {}) or {}
        job = self.records.load_json(link["job"], "job.json", {}) if link.get("job") else {}
        return bool(job and job["status"] in ACTIVE and any(not asset["active"] for asset in job["assets"]))

    def restore(self):
        for file in self.directory.glob("*/job.json"):
            job = self.records.load_json(file.parent.name, "job.json")
            if job and job.get("project_id"):
                self.store.generated_project_ids.add(job["project_id"])
            if job and job["status"] in ACTIVE:
                job.update(status="interrupted", error="平台重启。已保留出图记录，可继续未完成任务。")
                self.save(job)

    def close(self):
        self.closing.set()
        self.worker.shutdown(wait=False, cancel_futures=True)
        if self.flow:
            self.flow.close()

    def new(self, data, filename, planner, provider, ratio, entry="studio"):
        current_options = options(self.config)
        if entry == "director":
            planner = next((name for name in ("agy", "codex") if current_options["planning"].get(name)), None)
            provider = next((name for name in ("flow", "codex", "mj") if current_options["images"].get(name)), "local")
            if not planner:
                raise HTTPException(409, "自动导入需要已登录的剧本分析和生图服务")
        if planner not in current_options["planning"] or (provider not in current_options["images"] and provider != "local"):
            raise HTTPException(422, "模型选项无效")
        if provider == "local" and entry != "director":
            raise HTTPException(422, "本机后备生图仅用于新版导演台")
        if provider != "local" and not current_options["images"][provider]:
            raise HTTPException(409, "图像服务尚未配置")
        if ratio not in {"16:9", "9:16", "1:1"}:
            raise HTTPException(422, "画幅无效")
        ext = Path(filename).suffix.lower()
        if ext not in FORMATS or not data or len(data) > MAX_SCRIPT:
            raise HTTPException(422, "请选择不超过 8 MB 的 Word、Markdown 或 TXT 剧本")
        jid = uuid.uuid4().hex[:16]
        directory = self.directory / jid
        directory.mkdir()
        (directory / ("source" + ext)).write_bytes(data)
        title = re.sub(r'[\\/:*?"<>|\r\n]', "-", Path(filename).stem)[:90].strip(" .") or "新剧本"
        job = {"id": jid, "title": title, "ext": ext, "created": time.time(), "planner": planner,
               "provider": provider, "ratio": ratio, "status": "queued", "error": None,
               "project_id": None, "assets": [], "entry": entry,
               "fallback": entry == "director" and provider == "flow" and current_options["images"].get("codex", False)}
        self.save(job)
        self.worker.submit(self.run, jid)
        return self.public(job)

    def prepare(self, job):
        directory = self.directory / job["id"]
        source, _ = read_script_text(str(directory / ("source" + job["ext"])))
        if not source.strip() or len(source) > 120000:
            raise ValueError("剧本文字为空或超过 12 万字符")
        ready = existing_h3(source, job["title"] + ".md")
        if ready is None:
            try:
                data = plan_script(job["planner"], source, directory, job["ratio"])
                ready = plan_document(data, job["title"], job["ratio"])
            except (OSError, RuntimeError, ValueError):
                if job.get("entry") != "director" or job["planner"] != "agy" or not options(self.config)["planning"].get("codex"):
                    raise
                job.update(planner="codex", notice="Antigravity 分析未完成，已切换到 Codex 分析剧本。")
                self.save(job)
                data = plan_script("codex", source, directory, job["ratio"])
                ready = plan_document(data, job["title"], job["ratio"])
        markdown, assets = ready
        prepared = directory / "prepared"
        prepared.mkdir(exist_ok=True)
        source_path = prepared / (job["title"] + ".md")
        source_path.write_text(markdown, encoding="utf-8")
        root = directory / "素材"
        roots = [str(root / label) for label in KINDS.values()]
        for path in roots:
            Path(path).mkdir(parents=True, exist_ok=True)
        binding = {"asset_main_dir": str(root), "asset_roots": roots}
        project = self.store.create(str(source_path), lambda _: parse_h3(markdown, source_path.name),
                                    binding, director="new")
        self.store.update_state(project["id"], lambda state: state["settings"].update(aspect_ratio=job["ratio"]))
        job["project_id"] = project["id"]
        automatic = job.get("entry") == "director"
        if automatic:
            self.store.save_json(project["id"], "automatic_import.json", {"job": job["id"]})
        job["assets"] = [{**asset, "state": "photo" if asset["requires_photo"] else "waiting",
                          "versions": [], "active": None, "error": None} for asset in assets]
        self.save(job)
        self.refresh_matches(job)
        if automatic:
            self.reuse_assets(job)

    def reuse_assets(self, job):
        paths = {}
        try:
            library = scan_assets(self.config.get("asset_roots", []))
        except OSError:
            library = []
        for item in library:
            paths.setdefault((item["folder_type"], item["stem"].casefold()), []).append(item["path"])
        for asset in job["assets"]:
            hits = paths.get((KINDS[asset["kind"]], asset["name"].casefold()), [])
            if len(hits) == 1:
                try:
                    path = Path(hits[0])
                    if path.stat().st_size <= MAX_IMAGE:
                        self.add_version(job, asset, path.read_bytes(), "library")
                except (OSError, ValueError, Image.DecompressionBombError):
                    pass
            if not asset["active"] and asset["requires_photo"]:
                # Automatic imports produce a usable reference even when no matching product photo exists.
                asset.update(requires_photo=False, illustrative=True, state="waiting")
        self.save(job)

    def material(self, job, asset):
        return self.directory / job["id"] / "素材" / KINDS[asset["kind"]] / asset["filename"]

    def refresh_matches(self, job):
        pid = job["project_id"]
        storyboard = self.store.load_json(pid, "storyboard.json")
        config = self.store.asset_config(pid, self.config)
        matcher = AssetMatcher(config, str(Path(self.store.root, pid)))
        matches = match_storyboard(storyboard, matcher)
        overrides = self.store.load_json(pid, "slot_overrides.json", {}) or {}
        managed = {asset["label"]: asset for asset in job["assets"]}
        for gid, group in matches["groups"].items():
            for slot in group["images"]:
                key, name = str(slot["slot"]), slot["name"]
                asset = managed.get(name)
                if key in overrides.get(gid, {}):
                    exact = overrides[gid][key]
                elif asset and self.material(job, asset).is_file():
                    exact = asset["filename"]
                elif asset:
                    group["slots"].pop(key, None)
                    continue
                else:
                    continue
                group["slots"][key] = exact
            group["misses"] = [slot["name"] for slot in group["images"] if str(slot["slot"]) not in group["slots"]]
        self.store.save_json(pid, "matches_result.json", matches)
        binding = self.store.load_json(pid, "asset_directory.json")
        self.store.save_json(pid, "asset_directory.json", binding)

    def version_path(self, job, version):
        return self.directory / job["id"] / "versions" / (version + ".png")

    def available_project(self, job):
        pid = job["project_id"]
        return pid and self.store.load_json(pid, "storyboard.json") is not None

    def adopt(self, job, asset, version):
        if not self.available_project(job):
            raise HTTPException(409, "分镜项目已移除")
        pid = job["project_id"]
        # Mounting a new file while the video pipeline is submitting inputs would mix revisions.
        with self.pipeline._start_lock:
            if self.pipeline.is_running(pid) or self.store.get_state(pid).get("run_checkpoint"):
                raise HTTPException(409, "该项目正在生成视频，请在本轮完成后采用图片")
            dest = self.material(job, asset)
            roots = self.store.asset_config(pid, self.config).get("asset_roots", [])
            if dest.parent not in {Path(path) for path in roots}:
                raise HTTPException(409, "项目已改用其他素材目录，请先恢复该任务的素材目录")
            pending = dest.with_suffix(".png.pending")
            try:
                shutil.copyfile(self.version_path(job, version), pending)
                os.replace(pending, dest)
            finally:
                pending.unlink(missing_ok=True)
            image_source = next(item["provider"] for item in asset["versions"] if item["id"] == version)
            asset.update(active=version, error=None,
                         illustrative_active=bool(asset.get("illustrative") and image_source not in {"library", "upload"}))
            self.refresh_matches(job)
            self.save(job)

    def add_version(self, job, asset, content, provider):
        version = uuid.uuid4().hex
        path = self.version_path(job, version)
        path.parent.mkdir(exist_ok=True)
        if len(content) > MAX_IMAGE:
            raise ValueError("图片超过 32 MB")
        with Image.open(io.BytesIO(content)) as image:
            if image.width * image.height > 32_000_000:
                raise ValueError("图片像素超出预览支持范围")
            mode = "RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB"
            ImageOps.exif_transpose(image).convert(mode).save(path, "PNG")
        asset["versions"].append({"id": version, "provider": provider, "created": time.time()})
        asset.update(state="ready", error=None)
        asset.pop("flow_task", None)
        asset.pop("local_task", None)
        asset.pop("mj_task", None)
        self.save(job)
        if not asset["active"] and len(asset["versions"]) == 1:
            try:
                self.adopt(job, asset, version)
            except HTTPException as error:
                asset["error"] = str(error.detail)
                self.save(job)

    def render(self, job, asset):
        provider = next((name for name in ("flow", "local", "mj") if asset.get(name + "_task")),
                        job["provider"])
        prompt = asset["prompt"] + "\nClean single reference image. No subtitles, annotations, or collage."
        ratio = job["ratio"] if asset["kind"] == "location" else "1:1"
        if provider == "flow":
            if self.flow is None or self.flow.process.poll() is not None:
                try:
                    self.flow = FlowBridge()
                except (OSError, RuntimeError) as error:
                    raise FlowNotReady(str(error)) from error
            if not asset.get("flow_task"):
                asset["flow_task"] = self.flow.submit_image("liucheng-" + job["id"], prompt, ratio)
                self.save(job)
            image = self.flow.collect_image(*asset["flow_task"])
        elif provider == "local":
            image = render_local(self.config, self.pipeline, prompt, ratio, job["id"], asset,
                                 lambda: self.save(job), self.closing)
        elif provider == "mj":
            image = render_mj(self.config, self.pipeline, prompt, ratio, job["id"], asset,
                              lambda: self.save(job), self.closing)
        else:
            image = api_image(provider, prompt, ratio)
        self.add_version(job, asset, image, provider)

    def render_with_fallback(self, job, asset):
        while True:
            try:
                self.render(job, asset)
                return
            except (FlowJobFailed, FlowNotReady):
                if job.get("entry") != "director" or job["provider"] != "flow":
                    raise
                asset.pop("flow_task", None)
                if job.get("fallback"):
                    job.update(provider="codex", fallback=False, notice="Flow 未完成出图，已切换到 Codex。")
                else:
                    job.update(provider="local", notice="Flow 未完成出图，等待本机 ComfyUI 空闲后继续。")
            except (OSError, RuntimeError, ValueError):
                if job.get("entry") != "director" or job["provider"] != "codex" or asset.get("flow_task"):
                    raise
                job.update(provider="local", notice="云端未完成出图，等待本机 ComfyUI 空闲后继续。")
            self.save(job)

    def run(self, job_id, selected=None):
        job = self.get(job_id)
        try:
            if not job["project_id"]:
                job.update(status="planning", error=None)
                self.save(job)
                self.prepare(job)
            if not self.available_project(job):
                raise RuntimeError("分镜项目已移除")
            job.update(status="generating", error=None)
            self.save(job)
            for asset in job["assets"]:
                if selected and selected != asset["id"]:
                    continue
                if (not selected and job.get("entry") == "director"
                        and asset["state"] == "ready" and asset["versions"] and not asset["active"]):
                    try:
                        self.adopt(job, asset, asset["versions"][-1]["id"])
                    except HTTPException as error:
                        asset["error"] = str(error.detail)
                        self.save(job)
                    continue
                if asset["requires_photo"] or (not selected and asset["state"] in {"ready", "photo"}):
                    continue
                try:
                    asset.update(state="generating", error=None)
                    self.save(job)
                    self.render_with_fallback(job, asset)
                except Exception as error:
                    asset.update(state="error", error=error_text(error))
                    if isinstance(error, FlowJobFailed):
                        asset.pop("flow_task", None)
                    self.save(job)
                    if job["provider"] == "flow":
                        job["error"] = "Flow 出图暂停。可检查 Flow 后继续，或切换生图服务处理剩余素材。"
                        break
            job["status"] = "partial" if any(
                a["state"] != "ready" or (job.get("entry") == "director" and not a["active"]) for a in job["assets"]
            ) else "done"
        except Exception as error:
            job.update(status="error", error=error_text(error))
        finally:
            if job.get("provider") == "mj":
                release_mj_engine(self.config)
        self.save(job)

    def rerun(self, job_id, body):
        with self.lock:
            job = self.get(job_id)
            if job["status"] in ACTIVE:
                raise HTTPException(409, "任务进行中")
            planner, provider = body.get("planner", job["planner"]), body.get("provider", job["provider"])
            available = options(self.config)
            if not available["planning"].get(planner) and not job["project_id"]:
                raise HTTPException(409, "剧本分析服务尚未配置")
            if not available["images"].get(provider) and not (provider == "local" and job.get("entry") == "director"):
                raise HTTPException(409, "图像服务尚未配置")
            selected = body.get("asset")
            if selected:
                asset = self.asset(job, selected)
                if asset["requires_photo"]:
                    raise HTTPException(409, "此素材需要上传实拍图")
                prompt = body.get("prompt")
                if not isinstance(prompt, str) or not 12 <= len(prompt.strip()) <= 1800:
                    raise HTTPException(422, "请输入 12–1800 字符的素材提示词")
                if asset.get("flow_task") and (prompt != asset["prompt"] or provider != "flow"):
                    raise HTTPException(409, "请先查询现有 Flow 任务，再修改提示词或更换图像服务")
                if asset.get("mj_task") and (prompt.strip() != asset["prompt"] or provider != "mj"):
                    asset.pop("mj_task", None)
                if provider == "mj":
                    asset.pop("local_task", None)
                asset["prompt"] = prompt.strip()
            for item in job["assets"]:
                if provider != "mj":
                    item.pop("mj_task", None)
                else:
                    item.pop("local_task", None)
            if "provider" in body and (provider != job["provider"] or selected):
                job["fallback"] = False
            job.update(status="queued", planner=planner, provider=provider, error=None)
            self.save(job)
            self.worker.submit(self.run, job_id, selected)
            return self.public(job)

    def asset(self, job, asset_id):
        asset = next((value for value in job["assets"] if value["id"] == asset_id), None)
        if not asset:
            raise HTTPException(404, "素材不存在")
        return asset


def error_text(error):
    if isinstance(error, FlowJobFailed) and "tile menu" in str(error).lower():
        return "Flow 未返回原图。请在 Flow 页面查看这张图是否生成失败，或检查下载菜单。"
    if isinstance(error, (RuntimeError, ValueError, HTTPException)):
        return str(getattr(error, "detail", error))[:400]
    return f"处理失败（{type(error).__name__}），请检查输入或服务状态"


async def limited_body(req, limit):
    data = bytearray()
    async for chunk in req.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "文件过大")
        data.extend(chunk)
    return bytes(data)


def script_router(manager):
    api = APIRouter(prefix="/api/script-generation")

    @api.get("/options")
    def get_options():
        return options(manager.config)

    @api.get("/jobs")
    def jobs(entry: Literal["studio", "director"] | None = None, summary: bool = False):
        return manager.list(entry, summary)

    @api.post("/jobs")
    async def create(req: Request, filename: str, planner: str = "agy", provider: str = "flow",
                     ratio: str = "16:9", entry: Literal["studio", "director"] = "studio"):
        job = manager.new(await limited_body(req, MAX_SCRIPT), filename, planner, provider, ratio, entry)
        return manager.summary(job) if entry == "director" else job

    @api.get("/jobs/{job_id}")
    def get_job(job_id: str):
        return manager.public(manager.get(job_id))

    @api.post("/jobs/{job_id}/rerun")
    def rerun(job_id: str, body: dict):
        return manager.rerun(job_id, body)

    @api.get("/jobs/{job_id}/images/{version}")
    def image(job_id: str, version: str):
        job = manager.get(job_id)
        if not re.fullmatch("[a-f0-9]{32}", version) or not any(
            v["id"] == version for asset in job["assets"] for v in asset["versions"]
        ):
            raise HTTPException(404, "图片不存在")
        return FileResponse(manager.version_path(job, version), media_type="image/png")

    @api.put("/jobs/{job_id}/assets/{asset_id}")
    def select(job_id: str, asset_id: str, body: dict):
        with manager.lock:
            job = manager.get(job_id)
            asset = manager.asset(job, asset_id)
            if job["status"] in ACTIVE:
                raise HTTPException(409, "请等待出图任务完成后再采用图片")
            version = body.get("version")
            if not any(item["id"] == version for item in asset["versions"]):
                raise HTTPException(404, "图片版本不存在")
            manager.adopt(job, asset, version)
            return manager.public(job)

    @api.post("/jobs/{job_id}/assets/{asset_id}/photo")
    async def upload(job_id: str, asset_id: str, req: Request):
        data = await limited_body(req, MAX_IMAGE)
        with manager.lock:
            job = manager.get(job_id)
            asset = manager.asset(job, asset_id)
            if job["status"] in ACTIVE:
                raise HTTPException(409, "请等待出图任务完成后再上传")
            try:
                manager.add_version(job, asset, data, "upload")
            except (ValueError, OSError, Image.DecompressionBombError):
                raise HTTPException(422, "图片无效或超出大小限制") from None
            job["status"] = "done" if all(a["state"] == "ready" for a in job["assets"]) else "partial"
            manager.save(job)
            return manager.public(job)

    return api
