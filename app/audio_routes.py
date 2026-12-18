"""Project audio API. Uses the workbench's existing director and LAN access policy."""
import asyncio
import os
import tempfile
from pathlib import Path
from urllib.parse import unquote

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse

from . import project_audio as audio


def audio_status(store, pid, board):
    track = store.load_json(pid, "audio.json")
    if not track:
        return None
    try:
        return audio.plan(Path(store.root, pid), board, track)
    except ValueError as exc:
        return {**track, "error": str(exc), "ranges": {}}


def register(app, store, pipeline, asset_config, can_edit):
    route = "/api/projects/{pid}/audio"

    def check(pid, req):
        if not can_edit(req):
            raise HTTPException(403, "只读访问不能管理项目音频")
        asset_config(pid)

    def commit(pid, *, track=None, pending=None, mode=None):
        with pipeline._start_lock, store._lock(pid):
            board = store.load_json(pid, "storyboard.json")
            if not board:
                raise HTTPException(404, "项目不存在")
            if pipeline.is_running(pid) or store.get_state(pid, strict=True).get("run_checkpoint"):
                raise HTTPException(409, "请等本轮生成结束后再修改项目音频")
            root = Path(store.root, pid)
            if mode is not None:
                if mode not in audio.MODES:
                    raise HTTPException(422, "不支持此音频用途")
                track = track or store.load_json(pid, "audio.json")
                if not track:
                    raise HTTPException(404, "请先导入音频")
                track = dict(track, mode=mode)
                if pending:
                    destination = audio.master(root, track)
                    if not destination.exists():
                        os.replace(pending, destination)
                    else:
                        pending = None
            try:
                result = audio.plan(root, board, track)
            except ValueError as exc:
                if pending:
                    destination.unlink(missing_ok=True)
                raise HTTPException(422, str(exc)) from exc
            store.save_json(pid, "audio.json", track)
            store.log(pid, "项目音频已解除绑定" if not track else
                      f"项目音频已保存 · {track['name']} · {track['duration']:.3f} 秒 · {mode}")
            return {"audio": result}

    @app.post(route)
    async def upload_audio(pid: str, req: Request, mode: str = "source"):
        check(pid, req)
        name = Path(unquote(req.headers.get("X-Filename", "")).replace("\\", "/")).name
        if not name or len(name) > 255 or any(ord(c) < 32 for c in name):
            raise HTTPException(400, "文件名无效")
        if mode not in audio.MODES:
            raise HTTPException(422, "不支持此音频用途")
        with tempfile.TemporaryDirectory(dir=store.root, prefix="_audio_") as tmp:
            source = Path(tmp, "upload")
            pending = Path(tmp, "track.wav")
            with source.open("wb") as out:
                async for chunk in req.stream():
                    if out.tell() + len(chunk) > audio.MAX_BYTES:
                        raise HTTPException(413, "音频不能超过 128 MB")
                    out.write(chunk)
            try:
                track = await asyncio.to_thread(audio.normalize, source, name, pending)
            except (ValueError, OSError) as exc:
                raise HTTPException(422, str(exc)) from exc
            return commit(pid, track=track, pending=pending, mode=mode)

    @app.patch(route)
    def change_audio(pid: str, req: Request, mode: str):
        check(pid, req)
        return commit(pid, mode=mode)

    @app.delete(route)
    def unbind_audio(pid: str, req: Request):
        check(pid, req)
        return commit(pid)

    @app.get(route)
    def preview_audio(pid: str, req: Request):
        check(pid, req)
        track = store.load_json(pid, "audio.json")
        path = audio.master(Path(store.root, pid), track) if track else None
        if not path or not path.is_file():
            raise HTTPException(404, "项目音频不存在")
        return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})
