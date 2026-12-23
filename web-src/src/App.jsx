/* 主应用：状态与业务逻辑（移植自 app.js + access.js），组件树在 ./components 下 */
import { createContext, useContext, useEffect, useRef, useState } from "react";
import { useUI, UIProvider } from "./ui";
import { stLabel, assetRequest, videoUrl, aspectOptions } from "./api";
import { Background } from "./Background";
import { Header } from "./components/Header";
import { ProjectPane } from "./components/ProjectPane";
import { Detail } from "./components/Detail";
import { audioModes } from "./components/ProjectAudio";
import { AspectChoices, AssetDialog, AccessDialog, PickImage } from "./components/Dialogs";
import { ScriptStudio } from "./components/ScriptStudio";
import "./styles/automatic-import.css";

const WORKFLOW_LABELS = {
  optimized: "一采 + 二采（全能优化版）",
  optimized_base: "仅一采（优化版）",
};

const AppCtx = createContext(null);
export const useApp = () => useContext(AppCtx);
const AUTO_API = "/api/script-generation/jobs";
const CLASSIC = new URLSearchParams(location.search).get("mode") === "classic";

const DIRECTOR = CLASSIC ? "classic" : "new";
const LAST_PROJECT = "wall.lastProject." + DIRECTOR;
function directorOptions(options) {
  const headers = new Headers(options?.headers);
  headers.set("X-Director-Mode", DIRECTOR);
  return { ...options, headers };
}
const directorFetch = (url, options) => fetch(url, directorOptions(options));
const directorRequest = (url, options) => assetRequest(url, directorOptions(options));


function Inner() {
  const ui = useUI();
  const { toast, openModal, dialog, closeModal } = ui;

  // ── 全局状态 ──
  const [projects, setProjects] = useState([]);
  const [current, setCurrent] = useState(null);
  const [segData, setSegData] = useState(null);
  const [selected, setSelected] = useState(() => new Set());
  const [collapsed, setCollapsed] = useState(() => new Set());
  const [pendingPid, setPendingPid] = useState(null);
  const [tab, setTab] = useState("board");
  const [paneCollapsed, setPaneCollapsed] = useState(() => {
    try { return localStorage.getItem("paneCollapsed") === "1"; } catch { return false; }
  });
  const [comfy, setComfy] = useState({ txt: "ComfyUI：检测中…", cls: "" });
  const [stitchHist, setStitchHist] = useState([]);
  const [importing, setImporting] = useState(false);
  const [updatingStoryboard, setUpdatingStoryboard] = useState(false);
  const [inspectedId, setInspectedId] = useState(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [access, setAccess] = useState({ local: false, can_write: false, allow_remote: false });
  const [assetDlg, setAssetDlg] = useState(null);   // {file} | {pid}
  const [accessDlgOpen, setAccessDlgOpen] = useState(false);
  const [importTasks, setImportTasks] = useState([]);
  const automaticImport = !CLASSIC && access.automatic_script_import === true;
  const importLabel = automaticImport ? "导入剧本并自动配图" : "导入分镜表";

  // ── refs（并发/轮询守卫）──
  const currentRef = useRef(null);
  const segDataRef = useRef(null);
  const pendingRef = useRef(null);
  const loadRef = useRef(0);
  const busyRef = useRef(false);
  const accessRef = useRef(access);
  const inspectedRef = useRef(null);
  const sheetRef = useRef(false);
  const tmpRef = useRef({});   // 对话框内临时输入收集
  const followImport = useRef(null);
  currentRef.current = current;
  segDataRef.current = segData;
  accessRef.current = access;
  inspectedRef.current = inspectedId;
  sheetRef.current = sheetOpen;

  // ── ComfyUI 状态 ──
  const refreshComfy = async () => {
    try {
      const r = await directorFetch("/api/comfy").then(r => r.json());
      if (r.queue) setComfy({ txt: `ComfyUI · ${r.queue.running}跑/${r.queue.pending}等`, cls: "ok" });
    } catch { setComfy({ txt: "ComfyUI 不可达", cls: "bad" }); }
  };

  const stopComfy = async () => {
    if (!window.confirm("确定关闭由自动化平台启动的 ComfyUI 吗？")) return;
    try {
      const response = await directorFetch("/api/comfy/stop", { method: "POST" });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "关闭失败");
      setComfy({ txt: "ComfyUI 已关闭", cls: "bad" });
      toast("ComfyUI 已关闭");
    } catch (error) {
      toast(error.message || "关闭 ComfyUI 失败");
    }
  };

  // ── 素材缩略图 URL ──
  const thumbUrl = file =>
    `/api/thumb?pid=${encodeURIComponent(currentRef.current?.id || "")}&rev=` +
    encodeURIComponent(currentRef.current?.asset_revision ?? "") + "&file=" + encodeURIComponent(file);

  // 点击项目 / 圆点：同一项目不重复加载
  const loadProjectIfNeeded = pid => {
    if (!CLASSIC) rememberImport(null);
    if (pid === currentRef.current?.id) return;
    loadProject(pid);
  };

  // ── 项目列表 ──
  const loadProjects = async (openInitial = false) => {
    const r = await directorFetch("/api/projects").then(r => r.json());
    setProjects(r.projects || []);
    if (openInitial && !currentRef.current && !pendingRef.current && (r.projects || []).length) {
      let recent;
      try {
        recent = localStorage.getItem(LAST_PROJECT) || (CLASSIC && localStorage.getItem("wall.lastProject"));
      } catch {}
      const requested = new URLSearchParams(location.search).get("project");
      const first = r.projects.find(p => p.id === requested) || r.projects.find(p => p.id === recent) || r.projects[0];
      await loadProject(first.id);
    }
  };

  // ── 导入 ──
  const importScript = async (f, folder = "") => {
    const buf = await f.arrayBuffer();
    setImporting(true);
    try {
      // Re-importing the currently open H3 storyboard updates that project in
      // place. This keeps completed groups and lets the server mark only
      // changed prompt/image groups as pending instead of creating a duplicate.
      let target = currentRef.current;
      if (!(target?.storyboard?.format === "h3_markdown" && target.storyboard.source === f.name)) {
        // The import button can be used while another project is selected.
        // Look up the already imported project by its storyboard filename so
        // the same file never silently creates a duplicate project.
        const listed = await directorFetch("/api/projects").then(response => response.json());
        for (const item of listed.projects || []) {
          if (item.id === target?.id) continue;
          const detail = await directorFetch(`/api/projects/${encodeURIComponent(item.id)}`)
            .then(response => response.ok ? response.json() : null);
          if (detail?.storyboard?.format === "h3_markdown"
              && detail.storyboard.source === f.name) {
            target = detail;
            break;
          }
        }
      }
      if (target?.storyboard?.format === "h3_markdown"
          && target.storyboard.source === f.name) {
        if (folder && target.asset_directory?.asset_main_dir !== folder) {
          const binding = await directorFetch(
            `/api/projects/${encodeURIComponent(target.id)}/asset-directory`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ asset_main_dir: folder }),
            });
          const bindingResult = await binding.json();
          if (!binding.ok) throw new Error(bindingResult.detail || "素材目录更新失败");
        }
        await updateStoryboard(target.id, f);
        return;
      }
      const r = await directorFetch("/api/projects", {
        method: "POST",
        headers: { "X-Filename": encodeURIComponent(f.name), "X-Asset-Directory": encodeURIComponent(folder) },
        body: buf,
      });
      const txt = await r.text();
      let j = null;
      try { j = JSON.parse(txt); } catch { throw new Error("服务器返回非 JSON：" + txt.slice(0, 120)); }
      if (!r.ok) throw new Error(j.detail || r.status);
      await loadProjects();
      await loadProject(j.id);
    } finally {
      setImporting(false);
    }
  };

  const onFilePicked = async e => {
    const f = e.target.files[0];
    if (!f) return;
    e.target.value = "";
    if (importing || !accessRef.current.can_write) return;
    if (automaticImport) {
      setImporting(true);
      try {
        const query = new URLSearchParams({ filename: f.name, entry: "director" });
        const job = await directorRequest(AUTO_API + "?" + query, { method: "POST", body: f });
        rememberImport(job.id);
        setImportTasks(tasks => [job, ...tasks.filter(item => item.id !== job.id)]);
        toast("剧本已导入，开始自动准备分镜和素材");
      } catch (error) {
        toast(error.message);
      } finally {
        setImporting(false);
      }
      return;
    }
    if (accessRef.current.local) { setAssetDlg({ file: f }); return; }
    try { await importScript(f); } catch (error) { toast(error.message); }
  };

  function rememberImport(id) {
    followImport.current = id;
    try {
      if (id) sessionStorage.setItem("director.pendingImport", id);
      else sessionStorage.removeItem("director.pendingImport");
    } catch {}
  }

  async function retryAutomaticImport(job) {
    if (importing || !automaticImport) return;
    setImporting(true);
    try {
      const result = await directorRequest(AUTO_API + "/" + encodeURIComponent(job.id) + "/rerun", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      if (!result.project_id) rememberImport(result.id);
      setImportTasks(tasks => tasks.map(task => task.id === job.id
        ? { ...task, status: result.status, error: null, current_asset: null }
        : task));
    } catch (error) {
      toast(error.message);
    } finally { setImporting(false); }
  }

  useEffect(() => {
    if (!automaticImport) return;
    try { followImport.current = sessionStorage.getItem("director.pendingImport"); } catch {}
    let cancelled = false;
    let reading = false;
    async function refreshImports() {
      if (reading) return;
      reading = true;
      const pinned = followImport.current;
      try {
        const jobs = await directorRequest(AUTO_API + "?entry=director&summary=true");
        if (cancelled || followImport.current !== pinned) return;
        setImportTasks(jobs);
        const job = jobs.find(item => item.id === pinned);
        if (job?.project_id) {
          rememberImport(null);
          if (currentRef.current?.id !== job.project_id) await loadProject(job.project_id);
          await loadProjects();
        }
      } catch {
        // Assets continue on the server if the browser briefly loses its connection.
      } finally { reading = false; }
    }
    refreshImports();
    const timer = setInterval(refreshImports, 2000);
    return () => { cancelled = true; clearInterval(timer); };
  }, [automaticImport]);

  const updateStoryboard = async (pid, file) => {
    if (!file || updatingStoryboard || !accessRef.current.can_write) return;
    setUpdatingStoryboard(true);
    try {
      const response = await directorFetch(`/api/projects/${encodeURIComponent(pid)}/storyboard`, {
        method: "PUT",
        body: await file.arrayBuffer(),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "更新分镜失败");
      if (currentRef.current?.id === pid && (!pendingRef.current || pendingRef.current === pid)) {
        await loadProject(pid);
        setSelected(new Set(result.regenerate));
      }
      await loadProjects();
      const removed = result.removed.length ? `，移除 ${result.removed.length} 组` : "";
      toast(`分镜已更新，保留 ${result.retained.length} 组视频，${result.regenerate.length} 组待生成${removed}`);
    } catch (error) {
      toast(error.message);
    } finally {
      setUpdatingStoryboard(false);
    }
  };

  // ── 片段 ──
  const loadSegments = async () => {
    const cur = currentRef.current;
    if (!cur) return;
    const pid = cur.id;
    const segments = await directorFetch(`/api/projects/${pid}/segments`).then(r => r.json()).catch(() => null);
    if (currentRef.current?.id === pid && Array.isArray(segments?.videos)) setSegData(segments);
  };

  const loadStitchHistory = async () => {
    const cur = currentRef.current;
    if (!cur) return;
    const id = cur.id;
    try {
      const items = (await directorFetch(`/api/projects/${id}/stitch_history`).then(r => r.json())).items || [];
      if (currentRef.current?.id === id) setStitchHist(items);
    } catch { if (currentRef.current?.id === id) setStitchHist([]); }
  };

  // ── 项目详情 ──
  const loadProject = async pid => {
    const load = ++loadRef.current;
    const switching = currentRef.current?.id !== pid;
    setSheetOpen(false);
    pendingRef.current = pid;
    setPendingPid(pid);
    if (switching) {
      setSelected(new Set());
      setCollapsed(new Set());
      setInspectedId(null);
      const query = new URLSearchParams(location.search);
      setTab(!currentRef.current && query.get("project") === pid && query.get("tab") === "audio" ? "audio" : "board");
    }
    try {
      const r = await directorFetch("/api/projects/" + encodeURIComponent(pid));
      if (!r.ok) throw new Error("项目暂时无法读取");
      const project = await r.json();
      if (load !== loadRef.current) return;
      currentRef.current = project;
      setCurrent(project);
    } catch (error) {
      if (load === loadRef.current) {
        pendingRef.current = null;
        setPendingPid(null);
        currentRef.current = null;
        setCurrent(null);
        setSegData(null);
        toast(error.message);
      }
      return;
    }
    if (switching) setSegData(null);
    await Promise.all([loadSegments(), loadStitchHistory()]);
    if (load !== loadRef.current) return;
    pendingRef.current = null;
    setPendingPid(null);
    try { localStorage.setItem(LAST_PROJECT, pid); } catch {}
  };

  // ── 轮询（对应原 schedulePoll）──
  useEffect(() => {
    const timer = setInterval(async () => {
      const cur = currentRef.current;
      if (!cur || pendingRef.current || busyRef.current) return;
      busyRef.current = true;
      const { id } = cur;
      const load = loadRef.current;
      refreshComfy();
      try {
        const state = await directorFetch("/api/projects/" + id).then(r => r.json());
        if (currentRef.current?.id !== id || pendingRef.current || load !== loadRef.current) return;
        currentRef.current = state;
        setCurrent(state);
        await loadSegments();
        if (currentRef.current?.id !== id || pendingRef.current || load !== loadRef.current) return;
        loadProjects();
      } catch {} finally { busyRef.current = false; }
    }, 3000);
    return () => clearInterval(timer);
  }, []);

  // ── 访问权限（对应原 access.js）──
  const applyAccess = state => {
    if (!state.can_write) setTab(t => t === "audio" ? "board" : t);
    document.body.dataset.access = state.can_write ? "edit" : "view";
    setAccess(state);
    if (!state.local) setAccessDlgOpen(false);
  };
  const refreshAccess = async () => {
    try {
      const r = await directorFetch("/api/access", { cache: "no-store" });
      if (!r.ok) throw Error();
      applyAccess(await r.json());
    } catch { applyAccess({ local: false, can_write: false, allow_remote: false }); }
  };
  useEffect(() => {
    refreshAccess();
    const t = setInterval(refreshAccess, 4000);
    window.addEventListener("focus", refreshAccess);
    return () => { clearInterval(t); window.removeEventListener("focus", refreshAccess); };
  }, []);
  const setAllowRemote = async enabled => {
    try {
      const r = await directorFetch("/api/access", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ allow_remote: enabled }),
      });
      if (!r.ok) throw Error();
      applyAccess(await r.json());
      return { ok: true, msg: enabled ? "已允许远程操作" : "已切换为远程只读" };
    } catch { return { ok: false, msg: "保存失败，请重试" }; }
  };

  // ── 分镜墙交互 ──
  const showShot = (id, openSheet) => {
    setInspectedId(id);
    if (openSheet && window.matchMedia("(max-width: 760px)").matches) {
      setSheetOpen(true);
      requestAnimationFrame(() =>
        document.querySelector(".inspector-close")?.focus({ preventScroll: true }));
    }
  };
  const closeInspector = (restoreFocus = true) => {
    if (!sheetRef.current) return;
    setSheetOpen(false);
    if (restoreFocus) {
      const id = inspectedRef.current;
      document.querySelector(`.shot-tile[data-gid="${CSS.escape(String(id))}"] .shot-open`)
        ?.focus({ preventScroll: true });
    }
  };
  // 移动端退出窄屏时收起抽屉
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 760px)");
    const onChange = () => { if (!mq.matches) closeInspector(); };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  // 抽屉模式：inert 背景元素 + body class
  useEffect(() => {
    document.body.classList.toggle("wall-sheet-open", sheetOpen);
    const sel = ".wall-main, .wall-toolbar, #projectPane, #paneRail, .detail-head, .tabs, body > header";
    document.querySelectorAll(sel).forEach(el => { el.inert = sheetOpen; });
  }, [sheetOpen]);
  // Escape / Tab 焦点圈（对应原 storyboard.js document keydown）
  useEffect(() => {
    const onKey = event => {
      if (!sheetRef.current) return;
      const nested = !!document.querySelector("#modal:not(.hidden)");
      if (event.key === "Escape") {
        event.preventDefault();
        if (nested) {
          closeModal();
          document.querySelector(".inspector-close")?.focus();
        } else closeInspector();
      }
      if (event.key !== "Tab") return;
      const scope = nested ? document.getElementById("modal") : document.getElementById("shotInspector");
      if (!scope) return;
      const controls = Array.from(scope.querySelectorAll(
        "button:not(:disabled), input:not(:disabled), a[href], select, [tabindex='0'], video[controls]"))
        .filter(el => el.getClientRects().length);
      if (!controls.length) return;
      const at = controls.indexOf(document.activeElement);
      if (at === -1 || (event.shiftKey ? at === 0 : at === controls.length - 1)) {
        event.preventDefault();
        controls[event.shiftKey ? controls.length - 1 : 0].focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  // ── 选择（批量勾选）──
  const toggleSel = (id, on) => setSelected(prev => {
    const n = new Set(prev);
    if (on) n.add(id); else n.delete(id);
    return n;
  });
  const selectAll = () => setSelected(new Set((segDataRef.current?.groups || []).map(g => g.id)));
  const selectNone = () => setSelected(new Set());
  const selectPending = () =>
    setSelected(new Set((segDataRef.current?.groups || []).filter(g => g.status !== "done").map(g => g.id)));

  // ── 视频组折叠 ──
  const toggleGroup = (no, expand) => setCollapsed(prev => {
    const n = new Set(prev);
    if (expand === undefined) { if (n.has(no)) n.delete(no); else n.add(no); }
    else if (expand) n.delete(no); else n.add(no);
    return n;
  });
  const toggleWallGroups = () => {
    const videos = segDataRef.current?.videos || [];
    const allClosed = videos.every(v => collapsed.has(v.video_no));
    setCollapsed(allClosed ? new Set() : new Set(videos.map(v => v.video_no)));
  };

  // ── 查看 / 播放 ──
  const zoomImg = (file, name) =>
    openModal({ title: name, body: <img className="bigimg" src={thumbUrl(file) + "&original=1"} alt={name} /> });

  const playSegFull = (s, kindLabel) => {
    const name = s.filename || "";
    openModal({
      title: kindLabel + " · " + name,
      body: (<>
        <video controls autoPlay style={{ width: "100%", borderRadius: 10, background: "#000" }} src={videoUrl(s)} />
        <div style={{ marginTop: 12, textAlign: "right" }}>
          <a className="sbtn" href={videoUrl(s)} download={name}>⬇ 下载此片段</a>
        </div>
      </>),
    });
  };

  const playGroup = (gid, kind) => {
    const g = (segDataRef.current?.groups || []).find(x => x.id === gid);
    if (!g) return;
    const list = (g.segments || []).filter(s => s.kind === kind);
    if (!list.length) return;
    openModal({
      title: `${gid} · ${kind === "final" ? "成片" : kind === "pre" ? "一采" : "修脸前"}（${list.length}）`,
      body: list.map((s, i) => (
        <div className="mv" key={i}>
          <div className="mv-label">{i + 1}. {s.filename}</div>
          <video controls preload="metadata" src={videoUrl(s)} />
        </div>
      )),
    });
  };

  const openFinalFull = filename => {
    const cur = currentRef.current;
    openModal({
      title: "成品预览",
      body: <video controls autoPlay style={{ width: "100%", borderRadius: 10, background: "#000" }}
        src={`/api/final_video?pid=${encodeURIComponent(cur.id)}&filename=${encodeURIComponent(filename)}`} />,
    });
  };

  // ── 生成 ──
  const confirmGeneration = async ({ visibleIds = null, shotId = null, form = {} } = {}) => {
    const cur = currentRef.current;
    if (!cur || cur.running || !accessRef.current.can_write || (visibleIds && !selected.size)) return;
    if (projectImport && ["queued", "planning", "generating"].includes(projectImport.status)
        && projectImport.mounted < projectImport.total) {
      toast("正在自动生成并挂载素材，请等待本轮配图完成");
      return;
    }
    const all = (segDataRef.current?.groups) || [];
    const targets = all.filter(g => shotId != null ? g.id === shotId
      : selected.size ? selected.has(g.id) : g.status !== "done");
    const blocks = targets.map(g => g.id);
    const completed = targets.filter(g => g.status === "done").map(g => g.id);
    const rerun = completed.length > 0;
    const visible = visibleIds && new Set(visibleIds);
    const outside = visible ? blocks.filter(id => !visible.has(id)).length : 0;
    if (!blocks.length) { alert("没有待生成的镜头"); return; }

    const h3 = cur.storyboard?.format === "h3_markdown";
    let profiles = null, defProfile = "";
    if (h3) {
      try {
        const cfg = await directorFetch("/api/config").then(r => {
          if (!r.ok) throw new Error("无法读取工作流配置");
          return r.json();
        });
        profiles = Object.keys(cfg.h3_workflows || {});
        if (!profiles.length) throw new Error("没有配置可用的 H3 工作流");
        defProfile = profiles.includes(cfg.h3_default_workflow) ? cfg.h3_default_workflow : profiles[0];
      } catch (err) { alert(err.message); return; }
    }
    if (currentRef.current?.id !== cur.id || currentRef.current.running || !accessRef.current.can_write) return;
    const options = { ...form, force: rerun || !!form.force, workflow_profile: defProfile || undefined };
    const ratios = aspectOptions(accessRef.current.aspect_presets);
    const showAspect = ratios.length > 0 && form.aspect_ratio === undefined;
    if (showAspect) options.aspect_ratio = cur.state?.settings?.aspect_ratio || "";
    const ok = await dialog({
      title: rerun ? "确认重新生成" : "开始生成",
      body: (<>
        <p>将生成 <b>{blocks.length}</b> 个镜头：</p>
        {cur.audio && <p>项目音频 · {cur.audio.name} · {audioModes[cur.audio.mode]}</p>}
        {rerun && <p>已完成的 <b>{completed.join("、")}</b> 将使用当前素材重新生成。</p>}
        {outside > 0 && <p>其中有 <b>{outside}</b> 个已勾选镜头位于当前筛选之外。</p>}
        <p className="dim sm" style={{ maxHeight: "26vh", overflow: "auto", lineHeight: 1.7 }}>{blocks.join("、")}</p>
        {h3 ? (
          <p><label>采样模式 <select id="h3WorkflowProfile" defaultValue={defProfile}
            onChange={e => { options.workflow_profile = e.target.value; }}>
            {profiles.map(key => (
              <option key={key} value={key}>{WORKFLOW_LABELS[key] ?? key}</option>
            ))}
          </select></label></p>
        ) : null}
        {showAspect && <p><label>画幅比例 <select id="boardAspect" defaultValue={options.aspect_ratio}
          onChange={e => { options.aspect_ratio = e.target.value; }}>
          <AspectChoices options={ratios} />
        </select></label></p>}
        {!rerun && <label className="dlg-ck"><input type="checkbox" id="ckForceBoard" defaultChecked={options.force}
          onChange={e => { options.force = e.target.checked; }} />忽略缓存强制重跑</label>}
      </>),
      buttons: [
        { label: "取消", value: null },
        { label: rerun ? "确认重跑" : `开始生成（${blocks.length}）`, value: 1, primary: true },
      ],
    });
    if (!ok || currentRef.current?.id !== cur.id || currentRef.current.running || !accessRef.current.can_write) return;
    try {
      const r = await directorFetch(`/api/projects/${cur.id}/run`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ blocks, ...options }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.status);
      toast(`已启动 ${blocks.length} 个镜头的生成`);
      await loadProject(cur.id);
      setTab("gen");
    } catch (e) { alert("启动失败: " + e.message); }
  };

  const runFromBoard = options => confirmGeneration(options);

  const saveShotDuration = async (shotId, seconds) => {
    const pid = currentRef.current?.id;
    const result = await directorRequest(`/api/projects/${pid}/segments/${encodeURIComponent(shotId)}/duration`, {
      method: "PATCH", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seconds }),
    });
    if (currentRef.current?.id === pid) {
      await Promise.all([loadSegments(), loadProjects()]);
    }
    return result.seconds;
  };

  const runProject = async form => {
    const cur = currentRef.current;
    if (!cur || cur.running || !accessRef.current.can_write) return;
    const all = (segDataRef.current?.groups) || [];
    if (cur.storyboard?.format === "h3_markdown" || all.some(g => selected.has(g.id) && g.status === "done")) {
      return confirmGeneration({ form });
    }
    const blocks = selected.size ? [...selected] : all.filter(g => g.status !== "done").map(g => g.id);
    if (!blocks.length) { alert("没有待生成的镜头"); return; }
    const r = await directorFetch(`/api/projects/${cur.id}/run`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ blocks, ...form }),
    });
    if (!r.ok) alert("启动失败: " + (await r.json()).detail);
    else loadProject(cur.id);
  };

  const stopProject = async () => {
    const project = currentRef.current;
    if (!project?.running || !accessRef.current.graceful_stop) return;
    try {
      const response = await directorFetch(`/api/projects/${project.id}/stop`, { method: "POST" });
      if (!response.ok) throw new Error("停止请求未能保存，请重试");
      const result = await response.json();
      if (result.ok && currentRef.current?.id === project.id && currentRef.current.running) {
        setCurrent(value => value?.id === project.id && value.running
          ? { ...value, stop_requested: true } : value);
      }
    } catch (error) {
      toast(error.message);
    }
  };

  const saveAudio = async (pid, method, mode, file) => {
    const suffix = mode ? "?mode=" + encodeURIComponent(mode) : "";
    const result = await directorRequest("/api/projects/" + encodeURIComponent(pid) + "/audio" + suffix, {
      method, body: file,
      headers: file ? { "X-Filename": encodeURIComponent(file.name), "Content-Type": "application/octet-stream" } : {},
    });
    if (pid !== currentRef.current?.id || pendingRef.current) return;
    const project = { ...currentRef.current, audio: result.audio };
    currentRef.current = project;
    setCurrent(project);
  };

  // ── 合成 ──
  const stitchNow = async onDone => {
    const cur = currentRef.current;
    const all = (segDataRef.current?.groups) || [];
    const ready = all.filter(g => g.status === "done" || g.status === "qc_failed");
    const target = selected.size ? ready.filter(g => selected.has(g.id)) : ready;
    const blocks = target.map(g => g.id);
    try {
      const r = await directorFetch(`/api/projects/${cur.id}/stitch`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ blocks }),
      });
      const j = await r.json();
      if (j.ok) {
        await loadStitchHistory();
        toast("合成完成，可在右侧预览");
        onDone?.({ ok: true, msg: `✓ 合成完成（${blocks.length} 片段）` });
      } else onDone?.({ ok: false, msg: "失败: " + (j.detail || "") });
    } catch (e) { onDone?.({ ok: false, msg: "失败: " + e.message }); }
  };

  // ── 删除 / 回收站 ──
  const askDelete = async (pid, title) => {
    let moveVideos = true;
    const choice = await dialog({
      title: "删除项目",
      body: (<>
        <p>确认把项目 <b>{title}</b> 移入回收站？</p>
        <label className="dlg-ck"><input type="checkbox" id="ckPurgeVideos" defaultChecked
          onChange={e => { moveVideos = e.target.checked; }} />
          同时回收可确认归属的生成视频和归档片段</label>
        <p className="dim sm">移入回收站后可在回收站恢复；永久删除才会真正清理磁盘。</p>
      </>),
      buttons: [{ label: "取消", value: null }, { label: "移入回收站", value: 1, primary: true }],
    });
    if (!choice) return;
    const purge = moveVideos ? 1 : 0;
    try {
      const r = await directorFetch(`/api/projects/${pid}?purge_videos=${purge}`, { method: "DELETE" });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.status);
      if (currentRef.current?.id === pid) {
        currentRef.current = null;
        setCurrent(null);
        setSegData(null);
      }
      await loadProjects();
      toast(`已移入回收站${j.video_count ? "（含 " + j.video_count + " 个视频）" : ""}`);
    } catch (e) { alert("删除失败: " + e.message); }
  };

  const openTrash = async () => {
    const r = await directorFetch("/api/trash").then(r => r.json());
    const items = r.items || [];
    dialog({
      title: "回收站",
      body: items.length ? (<>
        <div className="trash-head">
          <span>共 {items.length} 项</span>
          <button className="danger sm-btn" onClick={() => emptyTrash()}>清空回收站</button>
        </div>
        <div className="trash-list">
          {items.map(t => (
            <div className="trash-row" key={t.tid}>
              <div className="tr-info">
                <b>{t.title || t.pid}</b>
                <span className="dim sm">{t.deleted_at_str || ""}</span>
                {t.video_count ? <span className="tag warn">含 {t.video_count} 视频</span> : null}
              </div>
              <div className="tr-actions">
                <button className="sm-btn" onClick={() => restoreTrash(t.tid)}>恢复</button>
                <button className="sm-btn danger" onClick={() => purgeTrash(t.tid)}>永久删除</button>
              </div>
            </div>
          ))}
        </div>
      </>) : <p className="dim">回收站是空的</p>,
      buttons: [{ label: "关闭", value: 1 }],
    });
  };
  const restoreTrash = async tid => {
    try {
      const r = await directorFetch(`/api/trash/${tid}/restore`, { method: "POST" });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.status);
      toast(`已恢复${j.videos_restored ? "（含 " + j.videos_restored + " 个视频）" : ""}`);
      closeModal();
      await loadProjects();
    } catch (e) { alert("恢复失败: " + e.message); }
  };
  const purgeTrash = async tid => {
    const ok = await dialog({
      title: "永久删除",
      body: <p className="warn">此操作不可撤销，项目和其中的视频文件都会被删除。</p>,
      buttons: [{ label: "取消", value: null }, { label: "永久删除", value: 1, primary: true }],
    });
    if (!ok) return;
    try {
      const r = await directorFetch(`/api/trash/${tid}`, { method: "DELETE" });
      if (!r.ok) throw new Error((await r.json()).detail);
      toast("已永久删除");
      closeModal();
      openTrash();
    } catch (e) { alert("删除失败: " + e.message); }
  };
  const emptyTrash = async () => {
    const ok = await dialog({
      title: "清空回收站",
      body: <p className="warn">当前导演台回收站内的项目及视频会被永久删除，不可撤销。</p>,
      buttons: [{ label: "取消", value: null }, { label: "清空", value: 1, primary: true }],
    });
    if (!ok) return;
    try {
      const r = await directorFetch("/api/trash/empty", { method: "POST" });
      const result = await r.json();
      if (!r.ok) throw new Error(result.detail || r.status);
      const count = result.video_count == null ? "" : `，含 ${result.video_count} 个视频`;
      if (result.failed?.length) {
        alert(`已清理 ${result.purged} 项${count}。还有 ${result.failed.length} 项未清理。\n${result.failed.map(item => item.reason).join("\n")}`);
        openTrash();
        return;
      }
      toast(`已清空 ${result.purged} 项${count}`);
      closeModal();
    } catch (e) { alert("清空失败: " + e.message); }
  };

  // ── 槽位图片 ──
  const applySlotImage = async (c, file) => {
    try {
      const r = await directorFetch(`/api/projects/${currentRef.current.id}/slot`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group: c.gid, slot: c.slot, file }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.status);
      closeModal();
      toast(`槽${c.slot} 已改为 ${file}`);
      await loadSegments();
    } catch (e) { alert("替换失败: " + e.message); }
  };
  const clearSlotImage = async c => {
    try {
      const r = await directorFetch(`/api/projects/${currentRef.current.id}/slot`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group: c.gid, slot: c.slot, file: null }),
      });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.status);
      closeModal();
      toast("已恢复自动匹配");
      await loadSegments();
    } catch (e) { alert("恢复失败: " + e.message); }
  };

  const pickImage = async (gid, slot, needName, curFile) => {
    if (accessRef.current.can_write !== true) {
      if (curFile) zoomImg(curFile, needName);
      else toast("此槽位暂无绑定图片");
      return;
    }
    let assets;
    try {
      assets = (await directorRequest("/api/assets/all?pid=" + encodeURIComponent(currentRef.current.id))).assets;
    } catch (error) { toast(error.message); return; }
    const groups = {};
    assets.forEach(a => { (groups[a.folder_type] = groups[a.folder_type] || []).push(a); });
    const ctx = { gid, slot, needName, curFile };
    dialog({
      title: "选择图片",
      body: <PickImage ctx={ctx} groups={groups} thumbUrl={thumbUrl}
        onPick={file => applySlotImage(ctx, file)} onClear={() => clearSlotImage(ctx)} />,
      buttons: [{ label: "关闭", value: 1 }],
    });
  };

  // ── 素材目录对话框提交 ──
  const saveAssetDialog = async (target, path) => {
    if (target.file) await importScript(target.file, path);
    else {
      await directorRequest("/api/projects/" + encodeURIComponent(target.pid) + "/asset-directory", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ asset_main_dir: path }),
      });
      if (currentRef.current?.id === target.pid) await loadProject(target.pid);
      toast("已保存本剧本的素材目录并重新配图");
    }
  };

  // ── 初始化 ──
  useEffect(() => {
    refreshComfy();
    loadProjects(true).catch(() => toast("项目列表暂时无法读取"));
  }, []);

  const badge = access.local ? "" : access.can_write ? "局域网 · 可操作" : "局域网 · 只读";
  const projectImport = automaticImport ? importTasks.find(item => item.project_id === current?.id) : null;

  const ctx = {
    projects, current, segData, selected, collapsed, pendingPid, tab,
    paneCollapsed, comfy, stitchHist, importing, inspectedId, sheetOpen,
    access, badge, automaticImport, importLabel, importTasks, projectImport, classicMode: CLASSIC, retryAutomaticImport,
    setTab, setPaneCollapsed, setSheetOpen, setInspectedId, setSelected, stopComfy,
    onFilePicked, importScript, updatingStoryboard, updateStoryboard,
    thumbUrl, refreshComfy, loadProjectIfNeeded,
    showShot, closeInspector,
    toggleSel, selectAll, selectNone, selectPending,
    toggleGroup, toggleWallGroups,
    runFromBoard, runProject, stopProject, stitchNow, saveShotDuration, saveAudio,
    askDelete, openTrash, restoreTrash, purgeTrash, emptyTrash,
    zoomImg, playGroup, playSegFull, openFinalFull, pickImage,
    saveAssetDialog, setAssetDlg, setAccessDlgOpen,
    refreshAccess, setAllowRemote,
  };

  return (
    <AppCtx.Provider value={ctx}>
      <a href="#main-content" className="skip-link">跳到主内容</a>
      <Background />
      <Header />
      <main id="main-content" className={paneCollapsed ? "pane-collapsed" : ""}>
        <ProjectPane />
        <Detail />
        <section id="empty" className={"empty" + (current ? " hidden" : "")}>
          <div className="empty-content">
            <div className="film-frame" aria-hidden="true"><span></span></div>
            <h1>{automaticImport ? "从剧本开始" : "从分镜表开始"}</h1>
            <p>{automaticImport ? "导入剧本后，平台自动拆分镜、生成缺少的素材并挂图。" :
              "导入分镜表，按视频查看镜头、提示词和参考图。"}</p>
            <button type="button" className="primary lg" disabled={importing}
                    onClick={() => document.getElementById("fileInput")?.click()}>{importLabel}</button>
            <p className="hint dim sm">支持 .md / .txt / .docx</p>
            {!automaticImport && <details className="import-format">
              <summary>查看分镜表格式</summary>
              <code>## 组01A 视频01·镜头1（描述）｜8.0 秒</code>
              <code>## 挂图**：槽1=值班室、槽2=李振三视图</code>
            </details>}
          </div>
        </section>
      </main>
      <AssetDialog target={assetDlg} onClose={() => setAssetDlg(null)} onSave={saveAssetDialog} />
      <AccessDialog open={accessDlgOpen} access={access} onClose={() => setAccessDlgOpen(false)}
                    onToggle={setAllowRemote} />
    </AppCtx.Provider>
  );
}

export default function App() {
  if (new URLSearchParams(location.search).get("mode") === "script") {
    return <ScriptStudio />;
  }
  return (
    <UIProvider>
      <Inner />
    </UIProvider>
  );
}
