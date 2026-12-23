# -*- coding: utf-8 -*-
"""流水线编排：整本剧本 → 逐块循环提交 ComfyUI → 状态落盘 → 可选拼接。"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import tempfile
import time
import uuid
from pathlib import Path

import requests

from .comfy_watchdog import ComfyWatchdog
from .aspect import PRESETS
from . import project_audio
from .matcher import AssetMatcher, match_storyboard
from .project import StateStorageError
from .project_media import skill_video_folder, sync_current_clips
from .runner import ComfyClient, ProgressListener
from .workflow import build_graph, find_director_node, ui_to_api
from .workflow_final import build_timeline_final


class Pipeline:
    def __init__(self, root_dir: str, store, config: dict):
        self.root = root_dir
        self.store = store
        self.config = config
        self._threads: dict[str, threading.Thread] = {}
        self._stop_flags: dict[str, threading.Event] = {}
        self._listeners: dict[str, ProgressListener] = {}
        self._start_lock = threading.Lock()
        self.watchdog = ComfyWatchdog(root_dir, config)

    # ── 设置合并 ──
    def _settings(self, pid: str, overrides: dict | None) -> dict:
        s = dict(self.config.get("defaults", {}))
        st = self.store.get_state(pid)
        s.update(st.get("settings") or {})
        if overrides:
            s.update({k: v for k, v in overrides.items() if k in (
                "seed", "width", "height", "fps", "continuity_from_prev",
                "strip_negative", "strip_meta", "audio_mode", "aspect_ratio")})
            self.store.update_state(pid, lambda x: x.__setitem__(
                "settings", {** (x.get("settings") or {}),
                             **{k: v for k, v in overrides.items()
                                if k in ("seed", "width", "height", "fps",
                                         "continuity_from_prev", "strip_negative",
                                         "strip_meta", "audio_mode", "aspect_ratio")}}))
        return s

    # ── 状态查询 ──
    def is_running(self, pid: str) -> bool:
        t = self._threads.get(pid)
        return bool(t and t.is_alive())

    # ── 模板 ──
    def _load_template_api(self, client: ComfyClient, profile=None):
        tpl_path = os.path.join(self.root, profile or self.config.get("workflow_template", ""))
        with open(tpl_path, encoding="utf-8") as f:
            ui = json.load(f)
        types = sorted({n["type"] for n in ui.get("nodes", [])
                        if int(n.get("mode", 0) or 0) not in (2, 4)})
        oi = client.object_info(types)
        api, warnings = ui_to_api(ui, oi)
        if profile:
            for node in api.values():
                optional = oi[node['class_type']]['input'].get('optional', {})
                dangling = [name for name, value in node['inputs'].items()
                            if isinstance(value, list) and len(value) == 2
                            and isinstance(value[0], str) and isinstance(value[1], int)
                            and value[0] not in api]
                for name in dangling:
                    if name not in optional:
                        raise ValueError(f"工作流必需输入连接至停用节点: {node['class_type']}.{name}")
                    del node['inputs'][name]
                    warnings.append(f"已忽略停用节点的可选输入: {node['class_type']}.{name}")
        return api, warnings

    def _h3_tail_reference(self, pid, bid, output):
        import av

        source = os.path.join(self.config["output_dir"], output.get("subfolder", ""),
                              output["filename"])
        with av.open(source) as video:
            frame = None
            for frame in video.decode(video=0):
                pass
        if frame is None:
            raise ValueError("上一组输出没有可用画面")
        name = "h3_tail_%s_%s.png" % (pid, bid)
        frame.to_image().save(os.path.join(self.config["comfyui_input_dir"], name))
        return name

    # ── 启动 ──
    def start(self, pid: str, only_blocks: list[str] | None = None,
              force: bool = False, dry_run: bool = False,
              overrides: dict | None = None, *, resume: bool = False) -> bool:
        with self._start_lock:
            if self.is_running(pid):
                return False
            run = self.store.get_state(pid, strict=True).get("run_checkpoint") if resume else {
                "blocks": only_blocks, "force": force, "overrides": overrides,
                "started": time.time(), "pending": None, "completed": [],
                "client_id": str(uuid.uuid4()),
            }
            if not dry_run:
                if not run:
                    return False
                self.store.update_state(pid, lambda st: st.update(
                    status="running", run_checkpoint=run))
                only_blocks, force, overrides = run["blocks"], run["force"], run["overrides"]
            ev = threading.Event()
            self._stop_flags[pid] = ev
            thread = threading.Thread(target=self._run_with_recovery, args=(
                pid, only_blocks, force, dry_run, overrides, ev, run, resume), daemon=True)
            self._threads[pid] = thread
            thread.start()
            return True

    def resume_interrupted(self):
        for project in self.store.list_projects():
            pid = project["id"]
            if self.store.get_state(pid).get("run_checkpoint"):
                self.start(pid, resume=True)

    def stop(self, pid: str) -> bool:
        with self._start_lock:
            if not self.is_running(pid):
                return False

            def request_stop(st):
                if run := st.get("run_checkpoint"):
                    run["stop_after"] = True

            state = self.store.update_state(pid, request_stop)
            run = state.get("run_checkpoint") or {}
            if not (run.get("pending") or {}).get("submitted"):
                self._stop_flags[pid].set()
            return True

    def _stop_requested(self, pid):
        state = self.store.get_state(pid, strict=True)
        return bool((state.get("run_checkpoint") or {}).get("stop_after"))

    @staticmethod
    def _finish_stop(state):
        block = (state.get("blocks") or {}).get(state.get("current_block"))
        if block and block.get("status") in ("running", "sampling"):
            if block.get("final"):
                block["status"] = "qc_failed" if (block.get("qc") or {}).get("ok") is False else "done"
            else:
                block["status"] = "stopped"
            block["progress"] = None
        state.update(status="stopped", current_block=None)
        state.pop("run_checkpoint", None)

    # ── 主循环 ──
    def _run_with_recovery(self, pid, only_blocks, force, dry_run, overrides,
                           stop_ev, run, resume):
        delay = 5
        while True:
            try:
                if resume:
                    run = self.store.get_state(pid, strict=True).get("run_checkpoint")
                    if not run:
                        return
                self._run(pid, only_blocks, force, dry_run, overrides, stop_ev, run, resume)
                return
            except StateStorageError as error:
                logging.getLogger(__name__).warning("项目 %s 状态暂不可用: %s", pid, error)
                if dry_run or stop_ev.wait(delay):
                    return
                resume = True
                delay = min(delay * 2, 30)

    def _run(self, pid, only_blocks, force, dry_run, overrides, stop_ev: threading.Event,
             run, resume):
        self._current_pid = pid
        store = self.store
        log = lambda message: store.log(pid, message)
        if stop_ev.is_set() or (run.get("stop_after") and not (run.get("pending") or {}).get("submitted")):
            store.update_state(pid, self._finish_stop)
            log("流水线结束：stopped")
            return
        if resume:
            log("恢复中断的生成批次，检查已提交镜头")
        try:
            client = ComfyClient(self.config.get("comfyui_api", "http://127.0.0.1:8188"),
                                 cache_dir=self.root)
            client.client_id = run.get("client_id") or client.client_id
        except Exception as e:
            store.log(pid, "初始化失败: %s" % e)
            store.update_state(pid, lambda x: x.__setitem__("status", "error"))
            return
        try:
            if not self.watchdog.wait(client, stop_ev, log):
                store.update_state(pid, self._finish_stop)
                log("流水线结束：stopped")
                return
            storyboard = store.load_json(pid, "storyboard.json")
            audio = project_audio.current(store, pid, storyboard)
            matcher = AssetMatcher(store.asset_config(pid, self.config), os.path.join(store.root, pid))
            matches = match_storyboard(storyboard, matcher)
            if storyboard.get("format") == "h3_markdown":
                for gid, slots in (store.load_json(pid, "slot_overrides.json", {}) or {}).items():
                    match = matches.get("groups", {}).get(gid)
                    if match:
                        match["slots"].update(slots)
                        match["misses"] = [img["name"] for img in match["images"]
                                           if str(img["slot"]) not in match["slots"]]
            store.save_json(pid, "matches_result.json", matches)

            is_h3 = storyboard.get("format") == "h3_markdown"
            profile = None
            if is_h3:
                profiles = self.config.get("h3_workflows", {})
                profile_key = (overrides or {}).get("workflow_profile") or self.config.get("h3_default_workflow", "optimized")
                if profile_key not in profiles:
                    raise ValueError("未知 H3 工作流配置: " + str(profile_key))
                profile = profiles[profile_key]
                store.log(pid, "H3 工作流: " + profile_key)
            while not stop_ev.is_set():
                try:
                    api_template, warnings = self._load_template_api(client, profile)
                    break
                except (requests.ConnectionError, requests.Timeout):
                    self.watchdog.wait(client, stop_ev, log, delay_first=True)
            else:
                store.update_state(pid, self._finish_stop)
                log("流水线结束：stopped")
                return
            for w in warnings:
                store.log(pid, "模板: " + w)
            director_nid = find_director_node(api_template)
            task_type_label = api_template[director_nid]["inputs"].get(
                "task_type", "r2v — 参考主体生视频(Reference to Video)")

            run_settings = self._settings(pid, overrides)
            if is_h3:
                template_inputs = api_template[director_nid]["inputs"]
                run_settings = dict(run_settings, fps=24, global_prompt="",
                                    width=int(template_inputs.get("width", 1280)),
                                    height=int(template_inputs.get("height", 736)))
            aspect = run_settings.pop("aspect_ratio", "")
            if aspect in PRESETS:
                _, width, height = PRESETS[aspect]
                ratio, _, tier = aspect.partition("@")
                run_settings.update(width=width, height=height, aspect_ratio=ratio)
                tier_label = f"（{tier} MP 档）" if tier else ""
                log(f"视频画幅 {ratio}{tier_label} · {width} × {height}")
            if storyboard.get("format") in ("final_v3", "h3_markdown"):
                blocks = list(storyboard.get("groups", []))
            else:
                blocks = [b for b in storyboard.get("blocks", []) if b.get("shots")]
            preceding = {group["id"]: prior["id"] for prior, group in zip(blocks, blocks[1:])} if is_h3 else {}
            if only_blocks:
                blocks = [b for b in blocks if b["id"] in only_blocks]
            if resume and run.get("stop_after"):
                blocks = [b for b in blocks if b["id"] == run["pending"]["block"]]

            store.update_state(pid, lambda x: x.update(
                {"status": "running", "error": None}))
            if not resume:
                log("开始：%d 个视频块%s" % (len(blocks), "（试运行）" if dry_run else ""))

            lst = ProgressListener(
                "ws://" + self.config.get("comfyui_api", "http://127.0.0.1:8188")
                .split("//", 1)[1], client.client_id)
            current_prompt = {"id": None}
            cur = {"bid": None}

            def on_progress(msg):
                data = msg.get("data") or {}
                t = msg.get("type")
                if t == "progress" and data.get("prompt_id") == current_prompt["id"] and cur["bid"]:
                    v, mx = data.get("value", 0), data.get("max") or 1

                    block_id = cur["bid"]
                    prompt_id = data["prompt_id"]

                    def m(st):
                        b = st["blocks"].get(block_id, {})
                        if b.get("prompt_id") != prompt_id or b.get("status") not in ("running", "sampling"):
                            return
                        b["progress"] = {"value": v, "max": mx, "pct": round(100 * v / mx, 1)}
                        b["status"] = "sampling"
                    try:
                        store.update_state(pid, m)
                    except Exception:
                        pass

            lst.start(on_progress)
            self._listeners[pid] = lst

            for blk in blocks:
                if stop_ev.is_set():
                    store.log(pid, "已被用户停止")
                    break
                bid = blk["id"]
                if bid in run.get("completed", []):
                    continue
                current_prompt["id"] = None
                cur["bid"] = bid
                st = store.get_state(pid, strict=True)
                bstate = (st.get("blocks") or {}).get(bid) or {}
                pending = run.get("pending") if resume else None
                pending = pending if pending and pending["block"] == bid else None
                checkpoint = st.get("run_checkpoint") or {}
                if checkpoint.get("stop_after"):
                    active = checkpoint.get("pending") or {}
                    if not active.get("submitted"):
                        break
                    if active.get("block") != bid:
                        continue
                    pending = active
                finished = bstate.get("finished", 0) or 0
                if (bstate.get("status") == "done" and (not is_h3 or bstate.get("final"))
                        and (not force or (resume and finished >= run["started"]))):
                    store.log(pid, "块 %s 已完成，跳过" % bid)
                    continue

                if pending:
                    graph = pending["graph"]
                else:
                    mr = (matches.get("groups") or matches.get("blocks") or {}).get(bid)
                    if not mr:
                        store.log(pid, "块 %s 无匹配结果，跳过" % bid)
                        continue
                    if mr.get("unmatched"):
                        store.log(pid, "块 %s 未匹配实体: %s" % (bid, "、".join(mr["unmatched"])))

                    # 参考图确保落 input 根
                    ref_names = {}
                    for slot, fn in (mr.get("slots") or {}).items():
                        try:
                            ref_names[slot] = matcher.ensure_in_input_root(fn)
                        except FileNotFoundError as e:
                            store.log(pid, "素材缺失: %s" % e)
                    mr = dict(mr, slots={k: v for k, v in ref_names.items()})

                    def m_mark(st, bid=bid):
                        b = st["blocks"].setdefault(bid, {})
                        b.update({"status": "running", "progress": {"value": 0, "max": 1, "pct": 0},
                                  "error": None, "started": time.time()})
                        st["current_block"] = bid
                    store.update_state(pid, m_mark)

                    try:
                        if storyboard.get("format") in ("final_v3", "h3_markdown"):
                            from .workflow_final import build_timeline_final as build_tl
                        else:
                            build_tl = build_timeline
                        if is_h3:
                            if blk.get("continuity"):
                                prior = (st.get("blocks") or {}).get(preceding.get(bid), {})
                                manual = (store.load_json(pid, "slot_overrides.json", {}) or {}).get(bid, {})
                                if not manual.get("1") and prior.get("status") == "done" and prior.get("final"):
                                    ref_names["1"] = self._h3_tail_reference(pid, bid, prior["final"])
                                    store.log(pid, "块 %s 使用上组尾帧作为显示器参考图" % bid)
                                elif not manual.get("1"):
                                    store.log(pid, "块 %s 独立提交，使用匹配的显示器参考图；可手动绑定上组尾帧" % bid)
                            missing = [img["name"] for img in blk["images"] if str(img["slot"]) not in ref_names]
                            if missing:
                                raise ValueError("H3 参考图未匹配: " + "、".join(missing))
                            mr = dict(mr, slots=ref_names)
                        timeline, meta = build_tl(blk, mr, run_settings, task_type_label)
                        # @图片N → <Picture N>（@ 是 UI 功能，API 提交必须转换，否则引用丢失+语句破碎）
                        from .at_convert import convert_at_mentions
                        for seg in timeline["segments"]:
                            gid_map = {g["id"]: g for g in storyboard.get("groups", [])}
                            g = gid_map.get(blk.get("id") or seg.get("id", ""), {})
                            seg["prompt"] = convert_at_mentions(
                                seg["prompt"], g.get("images", []))
                        if audio and audio["mode"] != "export":
                            project_audio.attach(timeline, audio, Path(store.root, pid), bid,
                                                 self.config["comfyui_input_dir"])
                            bounds = audio["ranges"][bid]
                            log(f"块 {bid} 项目音频 · {audio['mode']} · "
                                f"{bounds['start']/24:.3f}–{bounds['end']/24:.3f} 秒")
                        graph = build_graph(api_template, timeline, run_settings)
                        # 一采 model 直连 UNET（复刻手动点击拓扑，绕开 LoRA+Sage 链污染 AV 分支）
                        from .unet_direct import force_direct_unet
                        _dn = find_director_node(graph)
                        if not is_h3:
                            _chg, _msg = force_direct_unet(graph, _dn)
                            store.log(pid, "块 %s UNET 直连: %s" % (bid, _msg))
                    except Exception as e:
                        store.update_state(pid, lambda st, bid=bid, e=e:
                                           st["blocks"].setdefault(bid, {})
                                           .update({"status": "error", "error": str(e)}))
                        store.log(pid, "块 %s 构图失败: %s" % (bid, e))
                        continue

                if dry_run:
                    gp = os.path.join(store.root, pid, "graph_%s.json" % bid)
                    with open(gp, "w", encoding="utf-8") as f:
                        json.dump(graph, f, ensure_ascii=False, indent=2)
                    store.log(pid, "块 %s 试运行图已保存: %s（%d 段 %d 帧）" % (
                        bid, os.path.basename(gp), len(timeline["segments"]),
                        timeline["totalFrames"]))
                    store.update_state(pid, lambda st, bid=bid:
                                       st["blocks"].setdefault(bid, {})
                                       .update({"status": "done", "progress": None,
                                                "meta": meta}))
                    continue

                if stop_ev.is_set():
                    break
                result = self._execute_block(
                    client, pid, bid, graph, stop_ev, current_prompt, pending=pending)

                # ── 质检不合格自动重跑（换 seed，最多 3 次）──
                retry = pending.get("retry", 0) if pending else 0
                while result == "done" and retry < 3 and not stop_ev.is_set() and not self._stop_requested(pid):
                    st_now = store.get_state(pid, strict=True)
                    b_now = (st_now.get("blocks") or {}).get(bid) or {}
                    if b_now.get("status") != "qc_failed":
                        break
                    retry += 1
                    new_seed = int(run_settings.get("seed", 666)) + retry * 1000
                    store.log(pid, "块 %s 质检不合格，第 %d 次重跑（seed=%d）" % (
                        bid, retry, new_seed))
                    try:
                        graph_retry = json.loads(json.dumps(graph))
                        dn = find_director_node(graph_retry)
                        graph_retry[dn]["inputs"]["seed"] = new_seed
                        result = self._execute_block(
                            client, pid, bid, graph_retry, stop_ev, current_prompt, retry=retry)
                    except StateStorageError:
                        raise
                    except Exception as e:
                        store.log(pid, "块 %s 重跑失败: %s" % (bid, e))
                        break

                if result == "stopped":
                    break
                if not dry_run:
                    def mark_completed(st):
                        if checkpoint := st.get("run_checkpoint"):
                            checkpoint["completed"].append(bid)
                            checkpoint["pending"] = None
                    store.update_state(pid, mark_completed)
                    if is_h3:
                        self.sync_clips(pid)

            lst.stop()
            final = "stopped" if stop_ev.is_set() or self._stop_requested(pid) else "done"
            if is_h3 and final == "done":
                latest = store.get_state(pid, strict=True).get("blocks", {})
                if any(latest.get(blk["id"], {}).get("status") in ("error", "qc_failed") for blk in blocks):
                    final = "error"
            def finish(st):
                if final == "stopped" or (st.get("run_checkpoint") or {}).get("stop_after"):
                    self._finish_stop(st)
                    return
                st.update(status=final, current_block=None)
                if not dry_run:
                    st.pop("run_checkpoint", None)
            finished = store.update_state(pid, finish)
            if is_h3 and not dry_run:
                self.sync_clips(pid)
            store.log(pid, "流水线结束：%s" % finished["status"])
        except StateStorageError:
            raise
        except Exception as e:
            import traceback
            store.log(pid, "流水线异常: %s\n%s" % (e, traceback.format_exc()[-800:]))
            def fail(st):
                st.update(status="error", error=str(e))
                if not dry_run:
                    st.pop("run_checkpoint", None)
            store.update_state(pid, fail)
        finally:
            listener = self._listeners.pop(pid, None)
            if listener:
                listener.stop()

    def _execute_block(self, client, pid, bid, graph, stop, current_prompt, *, pending=None, retry=0):
        log = lambda message: self.store.log(pid, message)
        if pending:
            graph = pending["graph"]
            prompt_id = pending["prompt_id"]
            retry = pending.get("retry", 0)
        else:
            prompt_id = str(uuid.uuid4())
            pending = {"block": bid, "graph": graph, "prompt_id": prompt_id, "retry": retry}

            def checkpoint(st):
                if st.get("run_checkpoint"):
                    st["run_checkpoint"]["pending"] = pending
                    st["blocks"].setdefault(bid, {})["prompt_id"] = prompt_id
            self.store.update_state(pid, checkpoint)
        current_prompt["id"] = prompt_id
        if not self.watchdog.wait(client, stop, log):
            return "stopped"
        if pending.get("submitted"):
            # The request may have reached ComfyUI even if the previous reply was lost.
            result = self._wait_block(client, pid, bid, prompt_id, graph, stop)
            if result != "missing":
                return result
            if self._stop_requested(pid):
                log("块 %s 的任务已不在 ComfyUI 队列或历史中，按停止请求结束" % bid)
                return "stopped"
            log("块 %s 的任务已不在 ComfyUI 队列或历史中，正在重新提交" % bid)
        while not stop.is_set():
            try:
                # Record the attempt before sending, so a crashed client can reconcile it.
                pending["submitted"] = True
                def mark_attempt(st):
                    if run := st.get("run_checkpoint"):
                        if run.get("stop_after"):
                            return
                        run["pending"] = pending
                    st["blocks"].setdefault(bid, {}).update(
                        status="running", error=None, progress={"value": 0, "max": 1, "pct": 0})
                state = self.store.update_state(pid, mark_attempt)
                if stop.is_set() or (state.get("run_checkpoint") or {}).get("stop_after"):
                    return "stopped"
                actual_id = client.submit(graph, prompt_id)
                if actual_id != prompt_id:
                    raise RuntimeError("ComfyUI 不支持客户端指定任务编号")
                log("块 %s %s已提交 (%s)" % (bid, "重跑" if retry else "", prompt_id[:8]))
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError):
                self.watchdog.wait(client, stop, log, delay_first=True)
            except StateStorageError:
                raise
            except Exception as error:
                self.store.update_state(pid, lambda st: st["blocks"].setdefault(bid, {}).update(
                    status="error", error=str(error)))
                log("块 %s 提交失败: %s" % (bid, error))
                return "error"
            result = self._wait_block(client, pid, bid, prompt_id, graph, stop)
            if result != "missing":
                return result
            if self._stop_requested(pid):
                log("块 %s 的任务已不在 ComfyUI 队列或历史中，按停止请求结束" % bid)
                return "stopped"
            log("块 %s 的任务已不在 ComfyUI 队列或历史中，正在重新提交" % bid)
        return "stopped"

    def sync_clips(self, pid):
        try:
            return sync_current_clips(self.store, pid, self.config.get("output_dir"))
        except Exception as error:
            # The generated result is already committed. A derived copy must
            # never abort a running batch or clear its recovery checkpoint.
            logging.getLogger(__name__).exception("同步项目 %s 的当前片段失败", pid)
            self.store.log(pid, f"同步当前片段失败：{error}")
            return None

    def _wait_block(self, client, pid, bid, prompt_id, graph, stop_ev,
                    poll=5.0, timeout=7200):
        deadline = time.monotonic() + timeout
        missing = 0
        while not stop_ev.is_set() and time.monotonic() < deadline:
            try:
                queued, h = client.job(prompt_id)
            except (requests.RequestException, OSError, KeyError, ValueError):
                offline_start = time.monotonic()
                self.watchdog.wait(client, stop_ev, lambda msg: self.store.log(pid, msg), delay_first=True)
                deadline += time.monotonic() - offline_start
                missing = 0
                continue
            missing = 0 if queued or h else missing + 1
            if missing >= 3:
                return "missing"
            if h:
                stt = (h.get("status") or {}).get("status_str")
                if stt == "error":
                    msgs = []
                    for m in (h.get("status") or {}).get("messages", []):
                        if m and m[0] == "execution_error":
                            d = m[1]
                            msgs.append("%s(%s): %s" % (
                                d.get("node_type", "?"), d.get("node_id", "?"),
                                str(d.get("exception_message", ""))[:400]))
                    err = "\n".join(msgs) or "未知执行错误"

                    def m1(st, bid=bid, err=err):
                        st["blocks"].setdefault(bid, {}).update(
                            {"status": "error", "error": err})
                    store_ = self.store
                    store_.update_state(pid, m1)
                    store_.log(pid, "块 %s 执行失败:\n%s" % (bid, err))
                    return "error"
                if stt in ("success", "completed"):
                    vids = client.collect_videos(h, graph)
                    final = next((v for v in vids if v.get("final")), None)
                    allv = [v for v in vids]

                    # ── 根据提示词声源检查音轨，同时检查画面 ──
                    qc = None
                    from .qc_dialogue import (
                        _has_legal_voice_source, check_scripted_speech, speech_targets,
                    )
                    prompt_txt = self._block_prompt(bid, pid)
                    targets = speech_targets(prompt_txt)
                    track = self.store.load_json(pid, "audio.json") or {}
                    uses_original = track.get("mode") == "source"
                    expect_no_voice = not uses_original and not targets and not _has_legal_voice_source(prompt_txt)
                    if final and final.get("filename"):
                        vpath = os.path.join(
                            self.config.get("output_dir", ""),
                            final.get("subfolder", ""), final["filename"])
                        if os.path.isfile(vpath):
                            try:
                                from .qc_check import check_video
                                storyboard = self.store.load_json(pid, "storyboard.json") or {}
                                description = prompt_txt.partition("detailed_description\n")[2].partition("overall_soundscape\n")[0].lower()
                                fixed_camera = (storyboard.get("format") == "h3_markdown"
                                                and "[shot 2]" not in description
                                                and any(term in description for term in ("locked camera", "stable close-up", "angled close-up holds")))
                                qc = check_video(vpath, expect_no_voice=expect_no_voice,
                                                 fixed_camera=fixed_camera)
                                # ── 频段误报防线：无台词组"检出人声"先离线识别复核 ──
                                # 水下声/嗡鸣/脉冲等低频音效会落进 85-1200Hz 频段检测窗，
                                # 先用工作台自带离线 Whisper 复核：无字词→环境声误报，
                                # 转待听审（ok=None），不再烧换 seed 重跑；有字词→维持不合格。
                                if expect_no_voice and qc["ok"] is False and any(
                                        (r or "").startswith("音频:检出人声") for r in qc["reasons"]):
                                    vs = qc["audio"].get("voice_seconds", 0)
                                    try:
                                        from .qc_speech import transcribe
                                        heard = transcribe(vpath, None)
                                    except Exception as e:
                                        qc["ok"] = None
                                        qc["review"] = True
                                        qc["reasons"] = [r for r in qc["reasons"]
                                                         if not r.startswith("音频:检出人声")]
                                        qc["reasons"].append(
                                            "音频:频段疑似人声 %.1fs，离线识别不可用（%s），转待听审" % (vs, e))
                                    else:
                                        sample = "".join(w for _, _, w in heard)[:40].strip()
                                        if len(sample) >= 2:
                                            qc["reasons"].append(
                                                "音频:识别到疑似语音「%s」，维持不合格" % sample)
                                        else:
                                            qc["ok"] = None
                                            qc["review"] = True
                                            qc["reasons"] = [r for r in qc["reasons"]
                                                             if not r.startswith("音频:检出人声")]
                                            qc["reasons"].append(
                                                "音频:频段疑似人声 %.1fs，离线识别无语音（环境声误报），待听审" % vs)
                                if targets and not uses_original:
                                    dq = check_scripted_speech(vpath, targets, qc["audio"])
                                    qc["dialogue"] = dq
                                    if dq["ok"] is False:
                                        qc["ok"] = False
                                        qc["reasons"].append(dq["reason"])
                                    elif dq["ok"] is None:
                                        qc["review"] = True
                                        qc["reasons"].append(dq["reason"])
                                        if qc["ok"]:
                                            qc["ok"] = None
                                verdict = {True: "合格 ✓", False: "不合格 ✗", None: "待听审"}[qc["ok"]]
                                self.store.log(pid, "块 %s 质检: %s%s" % (
                                    bid, verdict, (" — " + " | ".join(qc["reasons"])) if qc["reasons"] else ""))
                                dq = qc.get("dialogue")
                                if dq and dq.get("note"):
                                    self.store.log(pid, "块 %s %s" % (bid, dq["note"]))
                            except Exception as e:
                                self.store.log(pid, "块 %s 质检异常: %s" % (bid, e))

                    storyboard = self.store.load_json(pid, "storyboard.json") or {}
                    def m2(st, bid=bid, v=allv, f=final, q=qc):
                        block = st["blocks"].setdefault(bid, {})
                        if (block.get("final") or block.get("outputs")) and block.get("final") != f:
                            st.setdefault("previous_media", []).append({
                                key: block[key] for key in ("final", "outputs", "archive") if key in block
                            })
                        block.update({
                            "status": "qc_failed" if q and q["ok"] is False else "done",
                            "progress": {"value": 1, "max": 1, "pct": 100},
                            "outputs": v, "final": f, "qc": q, "archive": None,
                            "finished": time.time(),
                            "clip_batch_id": (st.get("run_checkpoint") or {}).get("client_id"),
                        })
                    self.store.update_state(pid, m2)
                    fn = (final or {}).get("filename", "?")
                    self.store.log(pid, "块 %s 完成：%s" % (bid, fn))
                    return "done"
            stop_ev.wait(poll)
        if stop_ev.is_set():
            self.store.update_state(pid, lambda st, bid=bid:
                                    st["blocks"].setdefault(bid, {})
                                    .update({"status": "stopped"}))
            return "stopped"
        self.store.update_state(pid, lambda st, bid=bid:
                                st["blocks"].setdefault(bid, {})
                                .update({"status": "timeout"}))
        return "timeout"

    # ── 判断该组是否含台词（决定质检是否要求零人声）──
    def _block_prompt(self, bid: str, pid: str = "") -> str:
        """按组 id 取提示词原文。"""
        try:
            pid = pid or getattr(self, "_current_pid", "")
            if not pid:
                return ""
            sb = self.store.load_json(pid, "storyboard.json") or {}
            for g in (sb.get("groups") or sb.get("blocks") or []):
                if g.get("id") == bid:
                    return g.get("prompt") or g.get("raw_text") or "\n".join(
                        value for shot in g.get("shots", [])
                        for value in (shot.get("fields") or {}).values()
                        if isinstance(value, str))
        except Exception:
            pass
        return ""

    # ── 拼接（显式调用，前端勾选「合成成片」才触发）──
    def stitch(self, pid: str, blocks: list[str] | None = None) -> str:
        st = self.store.get_state(pid)
        state_blocks = st.get("blocks") or {}

        # 按 storyboard 顺序取组 ID，保证拼接顺序正确且不重复
        sb = self.store.load_json(pid, "storyboard.json") or {}
        order = [g["id"] for g in (sb.get("groups") or sb.get("blocks") or [])]
        if blocks:
            order = [b for b in order if b in blocks]

        finals = []
        final_ids = []
        seen_files = set()
        seen_ids = set()
        for bid in order:
            if bid in seen_ids:
                continue          # 同一组 ID 只拼一次
            seen_ids.add(bid)
            b = state_blocks.get(bid) or {}
            if b.get("status") not in ("done", "qc_failed"):
                continue
            f = b.get("final")
            if not f or not f.get("filename"):
                continue
            key = (f.get("subfolder", ""), f["filename"])
            if key in seen_files:
                continue          # 同一文件只拼一次
            seen_files.add(key)
            finals.append(f)
            final_ids.append(bid)

        if not finals:
            raise RuntimeError("没有可拼接的成片")
        out_dir = self.config.get("output_dir", "")
        title = sb.get("title", "film")
        safe = "".join(c for c in title if c.isalnum() or c in "_-") or "film"
        final_folder = skill_video_folder(
            self.store.load_json(pid, "asset_directory.json") or {}, sb, "成品")
        directory = final_folder or Path(out_dir)
        directory.mkdir(parents=True, exist_ok=True)
        out_path = directory / f"DIRECTOR_{safe[:64]}_{pid}_{uuid.uuid4().hex[:8]}_final.mp4"
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".mp4", delete=False) as temp:
            pending = Path(temp.name)
        try:
            paths = [os.path.join(out_dir, f.get("subfolder", ""), f["filename"])
                     for f in finals]
            audio = project_audio.current(self.store, pid, sb)
            if audio and audio["mode"] in ("source", "export"):
                project_audio.stitch(paths, pending, Path(self.store.root, pid), audio, final_ids)
            else:
                self._concat_videos(paths, str(pending))
            os.replace(pending, out_path)
        finally:
            pending.unlink(missing_ok=True)
        self.store.log(pid, "拼接完成（%d 个片段）: %s" % (len(finals), out_path))
        return str(out_path)

    @staticmethod
    def _concat_videos(paths: list[str], out_path: str):
        import av
        import numpy as np
        frames, audio_parts, rate = [], [], None
        W = H = None
        for p in paths:
            c = av.open(p)
            v = c.streams.video[0]
            if W is None:
                W, H = v.width, v.height
            for f in c.decode(video=0):
                frames.append(f.to_ndarray(format="rgb24"))
            c.close()
            c = av.open(p)
            if c.streams.audio:
                a = c.streams.audio[0]
                rate = rate or a.rate
                chunks = []
                for af in c.decode(audio=0):
                    arr = af.to_ndarray()
                    if arr.ndim == 2 and arr.shape[0] > arr.shape[1]:
                        arr = arr.T
                    chunks.append(arr)
                if chunks:
                    audio_parts.append(np.concatenate(chunks, axis=1))
            c.close()
        out = av.open(out_path, "w")
        vs = out.add_stream("libx264", rate=24)
        vs.width, vs.height = W, H
        vs.pix_fmt = "yuv420p"
        vs.options = {"crf": "12", "preset": "medium"}
        ast = None
        if audio_parts:
            ast = out.add_stream("aac", rate=rate)
            ast.layout = "stereo"
        for img in frames:
            fr = av.VideoFrame.from_ndarray(img, format="rgb24")
            for pkt in vs.encode(fr):
                out.mux(pkt)
        for pkt in vs.encode():
            out.mux(pkt)
        if audio_parts:
            audio = np.concatenate(audio_parts, axis=1)
            if audio.shape[0] == 1:
                audio = np.concatenate([audio, audio], axis=0)
            audio = audio[:2]
            for s0 in range(0, audio.shape[1], 1024):
                blk = audio[:, s0:s0 + 1024]
                if blk.shape[1] == 0:
                    break
                af = av.AudioFrame.from_ndarray(
                    np.ascontiguousarray(blk.astype(np.float32)),
                    format="fltp", layout="stereo")
                af.sample_rate = rate
                for pkt in ast.encode(af):
                    out.mux(pkt)
            for pkt in ast.encode():
                out.mux(pkt)
        out.close()
