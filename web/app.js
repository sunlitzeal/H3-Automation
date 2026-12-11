/* 分镜流水线 · 视频 → 镜头 看板 */
const $ = (s, el) => (el || document).querySelector(s);
const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
const esc = t => String(t ?? "").replace(/[&<>"]/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const escJs = t => esc(JSON.stringify(String(t ?? "")).slice(1, -1).replace(/'/g, "\\'"));

let current = null;
let segData = null;        // {groups, videos}
let pollTimer = null;
let pendingPid = null;
let projectLoad = 0;
let selected = new Set();  // 勾选的组 id
let collapsed = new Set(); // 折叠的视频号
let exportNeedsRender = false;

const stLabel = s => ({
  done: "完成", running: "运行中", sampling: "采样中", error: "出错",
  idle: "待跑", stopped: "已停止", timeout: "超时",
  qc_failed: "质检失败", pending: "待跑",
}[s] || "待跑");
const stClass = s => ({
  done: "ok", running: "run", sampling: "run",
  qc_failed: "warn", error: "err",
}[s] || "");

// ── ComfyUI 状态 ──
async function refreshComfy() {
  const el = $("#comfyStatus");
  try {
    const r = await fetch("/api/comfy").then(r => r.json());
    if (r.queue) {
      el.textContent = `ComfyUI · ${r.queue.running}跑/${r.queue.pending}等`;
      el.className = "comfy-status ok";
    }
  } catch { el.textContent = "ComfyUI 不可达"; el.className = "comfy-status bad"; }
}

// ══════════ 侧栏折叠 ══════════
let paneCollapsed = false;
try {
  paneCollapsed = localStorage.getItem("paneCollapsed") === "1";
} catch {}

function togglePane() {
  paneCollapsed = !paneCollapsed;
  applyPaneState();
  try { localStorage.setItem("paneCollapsed", paneCollapsed ? "1" : "0"); } catch {}
}

function applyPaneState() {
  const main = $("main");
  if (!main) return;
  main.classList.toggle("pane-collapsed", paneCollapsed);
  const t = $("#paneToggle");
  if (t) {
    t.setAttribute("aria-expanded", String(!paneCollapsed));
    t.setAttribute("aria-label", paneCollapsed ? "展开项目栏" : "折叠项目栏");
  }
  renderRailDots();
}

// 折叠时右侧的小圆点：每个项目一个点
function renderRailDots() {
  const box = $("#railDots");
  if (!box) return;
  const list = $$("#projectList li");
  const act = pendingPid || (current && current.id);
  box.innerHTML = list.map(li => {
    const id = li.dataset.id;
    const st = li.querySelector(".st");
    const stText = st ? st.textContent.trim() : "";
    let cls = "rail-dot";
    if (id === act) cls += " active";
    if (stText.includes("完成")) cls += " done";
    else if (stText.includes("出错") || stText.includes("失败")) cls += " err";
    const title = li.textContent.replace(/\s+/g, " ").trim().slice(0, 40);
    return `<div class="${cls}" data-id="${id}" title="${esc(title)}"
              role="button" tabindex="0" aria-label="打开项目 ${esc(title)}"
              onclick="railOpen('${id}')"
              onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();railOpen('${id}')}"></div>`;
  }).join("");
}

function railOpen(id) {
  if (id === (current && current.id)) return;
  pendingPid = id;
  highlightActive();
  loadProject(id);
}

// ══════════ 项目列表 ══════════
function highlightActive() {
  const act = pendingPid || (current && current.id);
  $$("#projectList li").forEach(li =>
    li.classList.toggle("active", li.dataset.id === act));
}

async function loadProjects(openInitial = false) {
  const r = await fetch("/api/projects").then(r => r.json());
  const act = pendingPid || (current && current.id);
  $("#projectList").innerHTML = r.projects.map(p => `
    <li data-id="${p.id}" class="${act === p.id ? "active" : ""}">
      <button class="pdel" title="移入回收站" aria-label="删除项目 ${esc(p.title)}"
        onclick="event.stopPropagation();askDelete('${p.id}','${escJs(p.title)}')">×</button>
      <span class="st ${p.status || "idle"}">${stLabel(p.status)}</span>
      ${esc(p.title)}
      <small>${Number(Number(p.total_seconds || 0).toFixed(1))} 秒<span class="project-shots">${(p.total_shots || p.total_groups) ? ` · ${p.total_shots || p.total_groups} 镜` : ""}</span></small>
    </li>`).join("");
  $$("#projectList li").forEach(li => li.onclick = () => {
    if (li.dataset.id === (current && current.id)) return;
    pendingPid = li.dataset.id;
    highlightActive();
    loadProject(li.dataset.id);
  });
  renderRailDots();
  updateCurrentCount();
  if (openInitial && !current && !pendingPid && r.projects.length) {
    let recent;
    try { recent = localStorage.getItem("wall.lastProject"); } catch {}
    const first = r.projects.find(p => p.id === recent) || r.projects[0];
    await loadProject(first.id);
  }
}

// ══════════ 导入 ══════════
$("#fileInput").onchange = async e => {
  const f = e.target.files[0];
  if (!f) return;
  e.target.value = "";
  if (!$("#assetSettings").hidden) {
    showAssetDialog({file: f});
    return;
  }
  try { await importScript(f); } catch (error) { toast(error.message); }
};

async function importScript(f, folder = "") {
  const buf = await f.arrayBuffer();
  $("#uploadBox").style.opacity = .5;
  $("#uploadBox").querySelector("div").textContent = "解析中…";
  try {
    const r = await fetch("/api/projects", {
      method: "POST",
      headers: { "X-Filename": encodeURIComponent(f.name), "X-Asset-Directory": encodeURIComponent(folder) },
      body: buf,
    });
    const txt = await r.text();
    let j = null;
    try { j = JSON.parse(txt); } catch {
      throw new Error("服务器返回非 JSON：" + txt.slice(0, 120));
    }
    if (!r.ok) throw new Error(j.detail || r.status);
    await loadProjects();
    await loadProject(j.id);
  } finally {
    $("#uploadBox").style.opacity = 1;
    $("#uploadBox").querySelector("div").innerHTML =
      '＋ 导入分镜表<br><small>支持 .md / .txt / .docx</small>';
  }
}

// ══════════ 项目详情 ══════════
async function loadProject(pid) {
  const load = ++projectLoad;
  const switching = current?.id !== pid;
  closeWallInspector(false);
  pendingPid = pid; highlightActive();
  $("#tab-board").innerHTML = `<p class="dim">加载中…</p>`;
  $("#tab-gen").innerHTML = ""; $("#tab-export").innerHTML = "";
  if (switching) {
    selected.clear();
    collapsed.clear();
    resetWall();
    $("#view-board").click();
  }

  try {
    const r = await fetch("/api/projects/" + encodeURIComponent(pid));
    if (!r.ok) throw new Error("项目暂时无法读取");
    const project = await r.json();
    if (load !== projectLoad) return;
    current = project;
  } catch (error) {
    if (load === projectLoad) {
      pendingPid = null;
      current = null;
      segData = null;
      $("#detail").classList.add("hidden");
      $("#empty").classList.remove("hidden");
      highlightActive();
      toast(error.message);
    }
    return;
  }
  if (switching) segData = null;
  $("#empty").classList.add("hidden");
  $("#detail").classList.remove("hidden");
  $("#projTitle").textContent = current.storyboard.title || pid;

  await Promise.all([loadSegments(), loadStitchHistory()]);
  if (load !== projectLoad) return;
  pendingPid = null;
  try { localStorage.setItem("wall.lastProject", pid); } catch {}
  renderBoard(); renderGen(); renderExport();
  updateCurrentCount();
  highlightActive();
  schedulePoll();
}

function updateCurrentCount() {
  if (!current || !segData?.groups) return;
  const count = $(`#projectList li[data-id="${CSS.escape(current.id)}"] .project-shots`);
  if (count) count.textContent = ` · ${segData.groups.length} 镜`;
}

async function loadSegments() {
  if (!current) return;
  const pid = current.id;
  const segments = await fetch(`/api/projects/${pid}/segments`).then(r => r.json()).catch(() => null);
  if (current?.id === pid && Array.isArray(segments?.videos)) segData = segments;
}

function schedulePoll() {
  clearInterval(pollTimer);
  let busy = false;
  pollTimer = setInterval(async () => {
    if (!current || pendingPid || busy) return;
    busy = true;
    const { id } = current;
    const load = projectLoad;
    refreshComfy();
    try {
      const state = await fetch("/api/projects/" + id).then(r => r.json());
      if (current?.id !== id || pendingPid || load !== projectLoad) return;
      current = state;
      await loadSegments();
      if (current?.id !== id || pendingPid || load !== projectLoad) return;
      refreshRunBar();
      refreshRunLog();
      renderBoard();
      await loadProjects();
    } catch {} finally { busy = false; }
  }, 3000);
}

// ══════════ Tabs ══════════
$$(".tab").forEach(b => {
  b.onclick = () => {
    if (b.dataset.tab !== "board") closeWallInspector(false);
    $$(".tab").forEach(x => {
      x.classList.remove("active");
      x.setAttribute("aria-selected", "false");
      x.tabIndex = -1;
    });
    b.classList.add("active");
    b.setAttribute("aria-selected", "true");
    b.tabIndex = 0;
    $$(".tabbody").forEach(x => x.classList.add("hidden"));
    $("#tab-" + b.dataset.tab).classList.remove("hidden");
    if (b.dataset.tab === "export" && current && exportNeedsRender) renderExport();
  };
  // 键盘左右切换
  b.addEventListener("keydown", e => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const tabs = $$(".tab");
    const i = tabs.indexOf(b);
    const next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    next.focus();
    next.click();
  });
});

function shotDetails(g) {
  const imgs = g.images || [];

  // 提示词拆成正向 / 负面
  const rawPrompt = g.prompt || "";
  let pos = rawPrompt, neg = g.negative || "";
  const mneg = rawPrompt.match(/\n*负面提示词：\n([\s\S]*)$/);
  if (mneg) {
    neg = mneg[1].trim();
    pos = rawPrompt.slice(0, mneg.index).trim();
  }
  const posId = "pos_" + g.id.replace(/[^A-Za-z0-9]/g, "_");
  const negId = "neg_" + g.id.replace(/[^A-Za-z0-9]/g, "_");

  return `
  <div class="scard" data-gid="${esc(g.id)}">
    <div class="inspector-status"></div>
    <div class="scard-body">
      <div class="scard-left">
        ${pos ? `
        <div class="prompt-box">
          <div class="pb-head">
            <span class="pb-title">分镜提示词</span>
            <button class="pb-btn" aria-expanded="false" aria-controls="${posId}" onclick="toggleText('${posId}', this)">展开全文</button>
            <button class="pb-btn" onclick="copyText('${posId}')">复制</button>
          </div>
          <div class="pb-body clamp" id="${posId}">${esc(pos)}</div>
        </div>` : `<div class="dim sm">无提示词</div>`}
        ${neg ? `
        <div class="prompt-box neg">
          <div class="pb-head">
            <span class="pb-title neg">负面提示词</span>
            <button class="pb-btn" aria-expanded="false" aria-controls="${negId}" onclick="toggleText('${negId}', this)">展开全文</button>
          </div>
          <div class="pb-body clamp neg" id="${negId}">${esc(neg)}</div>
        </div>` : ``}
      </div>

      <div class="scard-right">
        <div class="simg-label">挂图（${imgs.length}）
          <span class="dim sm">点击查看</span></div>
        <div class="simgs">
          ${imgs.length ? imgs.map(im => `
            <div class="imgcard ${im.file ? "" : "miss"}" role="button" tabindex="0"
                 aria-label="槽${im.slot} ${esc(im.name)}，查看参考图"
                 title="槽${im.slot} ${esc(im.name)}${im.file ? " → " + esc(im.file) : " （未匹配）"}&#10;查看参考图"
                 onclick="pickImage('${escJs(g.id)}', ${im.slot}, '${escJs(im.name)}', '${escJs(im.file || "")}')"
                 onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();pickImage('${escJs(g.id)}', ${im.slot}, '${escJs(im.name)}', '${escJs(im.file || "")}')}">
              <div class="imgbox">
                ${im.file
                  ? `<img loading="lazy" width="86" height="86"
                         src="${assetThumbUrl(im.file)}"
                         alt="${esc(im.name)}"
                         onerror="this.parentNode.classList.add('miss');this.remove()">`
                  : `<div class="imgph">?</div>`}
                <span class="img-edit">✎</span>
              </div>
              <div class="imglabel">
                <span class="islot">槽${im.slot}</span>
                <span class="imname">${esc(im.name)}</span>
              </div>
            </div>`).join("")
            : `<span class="dim sm">无挂图</span>`}
        </div>
      </div>
    </div>

    <div class="inspector-segments"></div>
  </div>`;
}

// ── 视频片段展示区 ──
const KIND_LABEL = { final: "成片", pre: "一采", pre_face: "修脸前" };
const KIND_ORDER = ["final", "pre", "pre_face"];

function renderSegments(g, segs) {
  if (!segs.length) {
    return `<div class="seg-empty dim sm">未生成视频片段</div>`;
  }
  // 按类型分组
  const byKind = {};
  segs.forEach(s => (byKind[s.kind] = byKind[s.kind] || []).push(s));

  const total = segs.length;
  let html = `
    <div class="segbar">
      <span class="segbar-title">视频片段（${total}）</span>
      ${KIND_ORDER.filter(k => byKind[k]).map(k =>
        `<span class="segpill ${k}">${KIND_LABEL[k]} ${byKind[k].length}</span>`
      ).join("")}
      <button class="segbar-btn" onclick="toggleAllSegs('${escJs(g.id)}', this)">收起片段</button>
    </div>
    <div class="seggrid expanded" id="seggrid_${gid2id(g.id)}" data-open="1">`;

  KIND_ORDER.forEach(kind => {
    const list = byKind[kind];
    if (!list) return;
    list.forEach((s, i) => {
      const idx = segs.indexOf(s) + 1;
      const name = s.filename || "";
      html += `
        <div class="segcard">
          <div class="segcard-head">
            <span class="segkind ${kind}">${KIND_LABEL[kind]}</span>
            <span class="segidx">#${idx}</span>
            <span class="segname" title="${esc(name)}">${esc(name)}</span>
          </div>
          <video class="segvideo" controls preload="none"
                 poster=""
                 src="/api/video?subfolder=${encodeURIComponent(s.subfolder || "")}&filename=${encodeURIComponent(name)}"></video>
          <div class="segcard-foot">
            <a class="segtool" href="/api/video?subfolder=${encodeURIComponent(s.subfolder || "")}&filename=${encodeURIComponent(name)}"
               download="${esc(name)}">⬇ 下载</a>
            <button class="segtool" onclick="copySegName('${escJs(name)}')">复制文件名</button>
            <button class="segtool" onclick="playSegFull('${escJs(name)}','${escJs(s.subfolder || "")}','${escJs(KIND_LABEL[kind])}')">全屏</button>
          </div>
        </div>`;
    });
  });

  html += `</div>`;
  return html;
}

function gid2id(s) { return String(s).replace(/[^A-Za-z0-9]/g, "_"); }

function toggleAllSegs(gid, btn) {
  const box = document.getElementById("seggrid_" + gid2id(gid));
  if (!box) return;
  const opening = box.dataset.open !== "1";
  box.dataset.open = opening ? "1" : "0";
  box.classList.toggle("expanded", opening);
  if (btn) btn.textContent = opening ? "收起片段" : "展开片段";
  if (opening) {
    // 展开时触发视频元数据加载
    box.querySelectorAll("video").forEach(v => {
      if (!v.src) return;
      v.preload = "metadata";
      if (!v.dataset.loaded) {
        v.load();
        v.dataset.loaded = "1";
      }
    });
  }
}

function copySegName(name) {
  navigator.clipboard.writeText(name).then(
    () => toast("已复制：" + name),
    () => toast("复制失败"));
}

function playSegFull(name, subfolder, kindLabel) {
  $("#modalTitle").textContent = kindLabel + " · " + name;
  $("#modalBody").innerHTML = `
    <video controls autoplay style="width:100%;border-radius:10px;background:#000"
      src="/api/video?subfolder=${encodeURIComponent(subfolder)}&filename=${encodeURIComponent(name)}"></video>
    <div style="margin-top:12px;text-align:right">
      <a class="sbtn" href="/api/video?subfolder=${encodeURIComponent(subfolder)}&filename=${encodeURIComponent(name)}"
         download="${esc(name)}">⬇ 下载此片段</a>
    </div>`;
  $("#modal").classList.remove("hidden");
}

// 展开/收起提示词
function toggleText(id, btn) {
  const el = document.getElementById(id);
  if (!el) return;
  const clamped = el.classList.toggle("clamp");
  btn.textContent = clamped ? "展开全文" : "收起";
  btn.setAttribute("aria-expanded", String(!clamped));
}
function copyText(id) {
  const el = document.getElementById(id);
  if (!el) return;
  navigator.clipboard.writeText(el.textContent).then(
    () => toast("已复制"),
    () => toast("复制失败"));
}

function onSelectionChanged() {
  updateSelInfo();
  refreshRunBar();
  refreshBoardRunBtn();
  exportNeedsRender = true;
}

// 只更新看板顶部的「生成选中镜头」按钮
function refreshBoardRunBtn() {
  const btn = $("#boardRunBtn");
  if (!btn) return;
  const all = (segData && segData.groups) || [];
  const pending = all.filter(g => g.status !== "done");
  const n = selected.size ? selected.size : pending.length;
  const running = current && current.running;
  btn.textContent = running
    ? "生成中…"
    : (selected.size
        ? `▶ 生成选中（${n} 镜）`
        : `▶ 生成待跑（${n} 镜）`);
  btn.disabled = running || n === 0;
}

// 从看板直接启动生成
async function runFromBoard() {
  const all = (segData && segData.groups) || [];
  const pending = all.filter(g => g.status !== "done");
  const blocks = selected.size
    ? [...selected]
    : pending.map(g => g.id);
  if (!blocks.length) { alert("没有待生成的镜头"); return; }

  const h3 = current.storyboard?.format === "h3_markdown";
  let workflowSelect = "";
  if (h3) {
    try {
      const cfg = await fetch("/api/config").then(r => {
        if (!r.ok) throw new Error("无法读取工作流配置");
        return r.json();
      });
      const profiles = Object.keys(cfg.h3_workflows || {});
      if (!profiles.length) throw new Error("没有配置可用的 H3 工作流");
      const select = document.createElement("select");
      select.id = "h3WorkflowProfile";
      profiles.forEach(key => {
        const option = new Option(key === "optimized" ? "H3 导演台全能工作流（优化版）" : key, key);
        if (key === cfg.h3_default_workflow) option.setAttribute("selected", "");
        select.add(option);
      });
      workflowSelect = '<p><label>工作流 ' + select.outerHTML + '</label></p>';
    } catch (err) {
      alert(err.message);
      return;
    }
  }

  const ok = await dialog({
    title: "开始生成",
    html: `<p>将生成 <b>${blocks.length}</b> 个镜头：</p>
      <p class="dim sm" style="max-height:26vh;overflow:auto;line-height:1.7">
      ${blocks.join("、")}</p>${workflowSelect}
      <label class="dlg-ck"><input type="checkbox" id="ckForceBoard">
        忽略缓存强制重跑</label>`,
    buttons: [
      { label: "取消", value: null },
      { label: `开始生成（${blocks.length}）`, value: 1, primary: true },
    ],
  });
  if (!ok) return;

  const force = $("#ckForceBoard") && $("#ckForceBoard").checked;
  try {
    const r = await fetch(`/api/projects/${current.id}/run`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ blocks, force, workflow_profile: $("#h3WorkflowProfile")?.value }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.status);
    toast(`已启动 ${blocks.length} 个镜头的生成`);
    await loadProject(current.id);
    $("#view-gen").click();
  } catch (e) {
    alert("启动失败: " + e.message);
  }
}

// 生成页：选择变化时同步数字（只改文本，不重建 DOM，保住输入框）
function refreshRunBar() {
  const gen = $("#tab-gen");
  if (!gen) return;
  const all = (segData && segData.groups) || [];
  const hasSel = selected.size > 0;
  const pool = hasSel ? all.filter(g => selected.has(g.id)) : all;
  const pending = all.filter(g => g.status !== "done");
  const count = hasSel ? pool.length : pending.length;

  // 按钮
  const btn = gen.querySelector("button.primary[onclick='runProject()']");
  if (btn) {
    btn.textContent = `▶ 开始生成（${count} 镜）`;
    btn.disabled = current.running || count === 0;
  }
  const stopBtn = $("#stopRunBtn");
  if (stopBtn) stopBtn.disabled = !current.running;
  // 提示条
  const hint = gen.querySelector(".runtarget");
  if (hint) {
    hint.textContent = hasSel
      ? `将生成：已选中的 ${pool.length} 个镜头`
      : `将生成：所有待跑镜头（${pending.length} 个）`;
  }

  // 统计卡数字
  const stats = gen.querySelectorAll(".gen-stats .stat b");
  if (stats.length >= 7) {
    const scopeVideos = new Set(pool.map(g => g.video_no)).size;
    const poolSec = pool.reduce((a, g) => a + (g.seconds || 0), 0);
    const done = pool.filter(g => g.status === "done").length;
    const pend = pool.filter(g => g.status !== "done").length;
    const failed = pool.filter(g => g.status === "qc_failed"
      || g.status === "error").length;
    stats[0].textContent = pool.length;
    stats[1].textContent = scopeVideos;
    stats[2].textContent = poolSec.toFixed(1);
    stats[3].textContent = done;
    stats[4].textContent = pend;
    stats[5].textContent = failed;
    stats[6].textContent = current.running ? "运行中" : "空闲";
    stats[5].closest(".stat").classList.toggle("err", failed > 0);
    const meter = $("#runProgress");
    if (meter) {
      meter.max = Math.max(1, pool.length);
      meter.value = done;
      $("#runProgressLabel").textContent = `${done} / ${pool.length} 镜已完成`;
    }
    // 第一个卡的标签跟着变
    const lbl = gen.querySelector(".gen-stats .stat span");
    if (lbl) lbl.textContent = hasSel ? "选中镜头" : "总镜头";
    const c0 = gen.querySelector(".gen-stats .stat");
    if (c0) c0.classList.toggle("sel", hasSel);
  }
}

function selectAll() {
  ((segData && segData.groups) || []).forEach(g => selected.add(g.id));
  applySelection();
}
function selectNone() { selected.clear(); applySelection(); }
function selectPending() {
  selected.clear();
  ((segData && segData.groups) || [])
    .filter(g => g.status !== "done").forEach(g => selected.add(g.id));
  applySelection();
}
function updateSelInfo() {
  const el = $("#selInfo");
  if (!el) return;
  const count = selected.size;
  const value = count ? `已勾选 ${count} 镜` : "批量选择";
  if (el.textContent !== value) el.textContent = value;
}

// ══════════ 图片选择器 ══════════
const assetDialog = $("#assetDialog");
const assetPath = $("#assetPath");
const assetFeedback = $("#assetFeedback");

async function assetRequest(url, options = {}) {
  const response = await fetch(url, {cache: "no-store", ...options});
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || "素材目录操作失败");
  return result;
}
let assetTarget = null;
function showAssetDialog(target) {
  assetTarget = target;
  const name = target.file ? target.file.name : current.storyboard.title;
  $("#assetTitle").textContent = name + " · 素材主目录";
  $("#saveAssets").textContent = target.file ? "导入并配图" : "保存本剧本目录";
  assetPath.value = target.file ? "" : current.asset_directory || "";
  assetFeedback.textContent = "";
  assetDialog.showModal();
}
$("#assetSettings").onclick = () => {
  if (current) showAssetDialog({pid: current.id});
};

function assetThumbUrl(file) {
  return "/api/thumb?pid=" + encodeURIComponent(current.id) + "&rev=" +
    encodeURIComponent(current.asset_revision) + "&file=" + encodeURIComponent(file);
}
$("#cancelAssets").onclick = () => assetDialog.close();
$("#browseAssets").onclick = async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const result = await assetRequest("/api/config/pick-folder", {method: "POST"});
    if (result.path) assetPath.value = result.path;
  } catch (error) { assetFeedback.textContent = error.message; }
  finally { button.disabled = false; }
};
$("#assetForm").onsubmit = async event => {
  event.preventDefault();
  const save = $("#saveAssets");
  save.disabled = true;
  const target = assetTarget;
  try {
    if (target.file) {
      await importScript(target.file, assetPath.value);
    } else {
      await assetRequest("/api/projects/" + encodeURIComponent(target.pid) + "/asset-directory", {
        method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({asset_main_dir: assetPath.value})
      });
      if (current?.id === target.pid) await loadProject(target.pid);
      toast("已保存本剧本的素材目录并重新配图");
    }
    assetDialog.close();
  } catch (error) {
    assetFeedback.textContent = error.message;
  } finally { save.disabled = false; }
};

async function pickImage(gid, slot, needName, curFile) {
  if (document.body.dataset.access !== "edit") {
    if (curFile) zoomImg(curFile, needName);
    else toast("此槽位暂无绑定图片");
    return;
  }
  let assets;
  try {
    assets = (await assetRequest("/api/assets/all?pid=" + encodeURIComponent(current.id))).assets;
  } catch (error) { toast(error.message); return; }
  const groups = {};
  assets.forEach(a => {
    (groups[a.folder_type] = groups[a.folder_type] || []).push(a);
  });
  const order = ["人物", "场景", "道具", "其他"];

  const tabs = order.filter(k => groups[k]);
  const firstTab = tabs[0] || "其他";

  const html = `
    <div class="pick-info">
      为 <b>${esc(gid)}</b> 的 <b>槽${slot}</b>（${esc(needName)}）指定图片
      ${curFile ? `<br><span class="dim sm">当前：${esc(curFile)}</span>` : `<br><span class="warn sm">当前未匹配</span>`}
    </div>
    <div class="pick-tabs">
      ${tabs.map((t, i) => `<button class="ptab ${i === 0 ? "active" : ""}"
        onclick="switchPickTab('${t}', this)">${t} (${groups[t].length})</button>`).join("")}
    </div>
    <input type="text" id="pickSearch" class="pick-search" placeholder="搜索素材名…"
      oninput="filterPick()">
    <div class="pick-grid" id="pickGrid"></div>
    <div class="pick-foot">
      <button onclick="clearSlotImage('${escJs(gid)}', ${slot})">清除指定（恢复自动）</button>
    </div>`;

  window._pickCtx = { gid, slot, needName, curFile, groups, tab: firstTab };
  dialog({ title: "选择图片", html,
           buttons: [{ label: "关闭", value: 1 }] });
  renderPickGrid();
}

function switchPickTab(t, btn) {
  $$(".ptab").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");
  window._pickCtx.tab = t;
  renderPickGrid();
}

function filterPick() { renderPickGrid(); }

function renderPickGrid() {
  const c = window._pickCtx;
  if (!c) return;
  const q = ($("#pickSearch")?.value || "").trim().toLowerCase();
  let list = c.groups[c.tab] || [];
  if (q) list = list.filter(a =>
    a.name.toLowerCase().includes(q) || a.stem.toLowerCase().includes(q));

  const grid = $("#pickGrid");
  if (!grid) return;
  grid.innerHTML = list.length ? list.map(a => `
    <div class="pick-item ${a.name === c.curFile ? "cur" : ""}" role="button" tabindex="0"
         aria-label="选择 ${esc(a.name)}"
         onclick="applySlotImage('${escJs(a.name)}')"
         onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();applySlotImage('${escJs(a.name)}')}"
         title="${esc(a.name)}">
      <div class="pick-img">
        <img loading="lazy" width="100" height="100"
             src="${assetThumbUrl(a.name)}"
             alt="${esc(a.name)}"
             onerror="this.parentNode.classList.add('miss');this.remove()">
      </div>
      <div class="pick-name">${esc(a.name)}</div>
      ${a.name === c.curFile ? `<span class="pick-cur">当前</span>` : ""}
    </div>`).join("")
    : `<p class="dim">没有匹配的素材</p>`;
}

async function applySlotImage(file) {
  const c = window._pickCtx;
  if (!c) return;
  try {
    const r = await fetch(`/api/projects/${current.id}/slot`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ group: c.gid, slot: c.slot, file }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.status);
    closeModal();
    toast(`槽${c.slot} 已改为 ${file}`);
    await loadSegments();
    renderBoard(); renderGen(); renderExport();
  } catch (e) { alert("替换失败: " + e.message); }
}

async function clearSlotImage(gid, slot) {
  try {
    const r = await fetch(`/api/projects/${current.id}/slot`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ group: gid, slot, file: null }),
    });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.status);
    closeModal();
    toast("已恢复自动匹配");
    await loadSegments();
    renderBoard(); renderGen(); renderExport();
  } catch (e) { alert("恢复失败: " + e.message); }
}

// 图片放大（点放大镜或长按）
function zoomImg(file, name) {
  $("#modalTitle").textContent = name;
  $("#modalBody").innerHTML =
    `<img class="bigimg" src="${assetThumbUrl(file)}" alt="${esc(name)}">`;
  $("#modal").classList.remove("hidden");
}

// 播放某组的片段
function playGroup(gid, kind) {
  const g = ((segData && segData.groups) || []).find(x => x.id === gid);
  if (!g) return;
  const list = (g.segments || []).filter(s => s.kind === kind);
  if (!list.length) return;
  $("#modalTitle").textContent =
    `${gid} · ${kind === "final" ? "成片" : kind === "pre" ? "一采" : "修脸前"}（${list.length}）`;
  $("#modalBody").innerHTML = list.map((s, i) => `
    <div class="mv"><div class="mv-label">${i + 1}. ${esc(s.filename)}</div>
      <video controls preload="metadata"
        src="/api/video?subfolder=${encodeURIComponent(s.subfolder || "")}&filename=${encodeURIComponent(s.filename)}"></video>
    </div>`).join("");
  $("#modal").classList.remove("hidden");
}
function closeModal() {
  $("#modal").classList.add("hidden");
  $$("#modalBody video").forEach(v => { v.pause(); v.src = ""; });
}
$("#modal").onclick = e => { if (e.target.id === "modal") closeModal(); };

// ══════════ 生成进度 ══════════
function renderGen() {
  const st = current.state || {};
  const all = (segData && segData.groups) || [];
  const s = Object.assign({ seed: 666, width: 1280, height: 736 }, st.settings || {});

  // 统计范围：有选中看选中，否则看全部
  const hasSel = selected.size > 0;
  const pool = hasSel ? all.filter(g => selected.has(g.id)) : all;
  const scopeVideos = new Set(pool.map(g => g.video_no)).size;
  const poolSec = pool.reduce((a, g) => a + (g.seconds || 0), 0);
  const done = pool.filter(g => g.status === "done").length;
  const pending = pool.filter(g => g.status !== "done").length;
  const failed = pool.filter(g => g.status === "qc_failed"
    || g.status === "error").length;

  $("#tab-gen").innerHTML = `
    <div class="generation-overview">
    <div class="runtarget-bar">
      <span class="runtarget">${hasSel
        ? `将生成：已选中的 ${pool.length} 个镜头`
        : `将生成：所有待跑镜头（${pending} 个）`}</span>
    </div>
    <div class="gen-stats">
      <div class="stat ${hasSel ? "sel" : ""}">
        <b>${pool.length}</b><span>${hasSel ? "选中镜头" : "总镜头"}</span></div>
      <div class="stat"><b>${scopeVideos}</b><span>涉及视频</span></div>
      <div class="stat ok"><b>${poolSec.toFixed(1)}</b><span>总秒数</span></div>
      <div class="stat good"><b>${done}</b><span>已完成</span></div>
      <div class="stat"><b>${pending}</b><span>待生成</span></div>
      <div class="stat ${failed ? "err" : ""}"><b>${failed}</b><span>失败</span></div>
      <div class="stat"><b>${current.running ? "运行中" : "空闲"}</b><span>状态</span></div>
    </div>
    <div class="run-meter">
      <label for="runProgress" id="runProgressLabel">${done} / ${pool.length} 镜已完成</label>
      <progress id="runProgress" max="${Math.max(1, pool.length)}" value="${done}"></progress>
    </div>
    </div>
    <div class="generation-workspace">
      <section class="runbar" aria-labelledby="run-settings">
        <h2 id="run-settings">生成设置</h2>
        <label class="run-field">Seed <input type="number" id="inSeed" value="${s.seed}" class="num"></label>
        <div class="run-size">
          <label class="run-field">宽度 <input type="number" id="inW" value="${s.width}" step="32" class="num"></label>
          <label class="run-field">高度 <input type="number" id="inH" value="${s.height}" step="32" class="num"></label>
        </div>
        <label><input type="checkbox" id="ckForce"> 强制重跑</label>
        <div class="run-actions">
          <button class="primary" onclick="runProject()" ${current.running || !(hasSel ? pool.length : pending) ? "disabled" : ""}>
            ▶ 开始生成（${hasSel ? pool.length : pending} 镜）</button>
          <button id="stopRunBtn" class="danger" onclick="stopProject()" ${current.running ? "" : "disabled"}>停止</button>
        </div>
      </section>
      <section class="run-console" aria-labelledby="run-log-title">
        <h2 id="run-log-title">运行日志</h2>
        <div class="logbox" id="runLog" tabindex="0" aria-labelledby="run-log-title"></div>
      </section>
    </div>`;
  refreshRunLog();
}

function refreshRunLog() {
  const box = $("#runLog");
  if (!box) return;
  const log = (current.state?.log || []).slice(-120).join("\n");
  const text = log || "启动生成后，运行日志会显示在这里。";
  if (text !== box.textContent) {
    const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
    box.textContent = text;
    if (atEnd) box.scrollTop = box.scrollHeight;
  }
}

async function runProject() {
  const all = (segData && segData.groups) || [];
  const blocks = selected.size
    ? [...selected]
    : all.filter(g => g.status !== "done").map(g => g.id);
  if (!blocks.length) { alert("没有待生成的镜头"); return; }
  const r = await fetch(`/api/projects/${current.id}/run`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      blocks, force: $("#ckForce").checked,
      seed: +$("#inSeed").value, width: +$("#inW").value, height: +$("#inH").value,
    }),
  });
  if (!r.ok) alert("启动失败: " + (await r.json()).detail);
  else loadProject(current.id);
}
async function stopProject() {
  await fetch(`/api/projects/${current.id}/stop`, { method: "POST" });
  setTimeout(() => loadProject(current.id), 800);
}

// ══════════ 合成导出 ══════════
let stitchHist = [];

async function loadStitchHistory() {
  if (!current) return;
  const id = current.id;
  try {
    const items = (await fetch(`/api/projects/${id}/stitch_history`)
      .then(r => r.json())).items || [];
    if (current?.id === id) stitchHist = items;
  } catch { if (current?.id === id) stitchHist = []; }
}

function renderExport() {
  exportNeedsRender = false;
  const all = (segData && segData.groups) || [];
  const ready = all.filter(g => g.status === "done" || g.status === "qc_failed");
  const target = selected.size ? ready.filter(g => selected.has(g.id)) : ready;
  const totalSec = target.reduce((a, g) => a + (g.seconds || 0), 0);
  const latest = stitchHist[0];

  $("#tab-export").innerHTML = `
    <div class="export-layout">
      <div class="export-main">
        <h3>合成成片</h3>
        <p class="dim sm">点击按钮才会开始合成。将按镜头顺序拼接
          <b>${target.length}</b> 个片段，预计 <b>${totalSec.toFixed(1)}</b> 秒。</p>
        <div class="export-list">
          ${target.length ? target.map((g, i) => `
            <div class="exp-row">
              <span class="exp-idx">${i + 1}</span>
              <span class="exp-id">${esc(g.id)}</span>
              <span class="exp-title">${esc(g.desc || g.title || "")}</span>
              <span class="exp-sec">${g.seconds}s</span>
              <span class="${g.qc && g.qc.ok ? "ok" : g.qc && g.qc.ok === false ? "err" : "dim"}">
                ${g.qc && g.qc.ok ? "✓" : g.qc && g.qc.ok === false ? "✗" : "—"}</span>
            </div>`).join("") : `<p class="dim">没有可合成的片段</p>`}
        </div>
        <button class="primary lg" onclick="stitchNow()" ${target.length ? "" : "disabled"}>
          🎬 合成成片（${target.length}）</button>
        <div id="stitchResult" class="stitch-result"></div>
      </div>

      <div class="export-side">
        <div class="player-box">
          <div class="player-head">
            <span>成品预览</span>
            ${latest ? `<span class="dim sm">${esc(latest.time_str || "")}</span>` : ""}
          </div>
          ${latest ? `
            <video class="final-player" controls preload="metadata"
              src="/api/final_video?pid=${encodeURIComponent(current.id)}&filename=${encodeURIComponent(latest.filename)}"></video>
            <div class="player-meta">
              <span>${esc(latest.filename)}</span>
              <span class="dim sm">${fmtSize(latest.size)} · ${latest.count} 片段</span>
            </div>
            <div class="player-acts">
              <a class="sbtn" href="/api/final_video?pid=${encodeURIComponent(current.id)}&filename=${encodeURIComponent(latest.filename)}"
                 download="${esc(latest.filename)}">下载</a>
              <button class="sbtn" onclick="openFinalFull('${escJs(latest.filename)}')">全屏</button>
            </div>
          ` : `<div class="player-empty">
              <div class="pe-icon">🎬</div>
              <p class="dim sm">还没有合成过成片</p>
              <p class="dim sm">点击左侧「合成成片」后在这里预览</p>
            </div>`}
        </div>

        ${stitchHist.length > 1 ? `
        <div class="hist-box">
          <div class="hist-head">合成历史（${stitchHist.length}）</div>
          <div class="hist-list">
            ${stitchHist.map((h, i) => `
              <div class="hist-row ${i === 0 ? "cur" : ""}"
                   onclick="playHist(${i})" role="button" tabindex="0"
                   onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();playHist(${i})}">
                <span class="hist-idx">${i + 1}</span>
                <span class="hist-name">${esc(h.filename)}</span>
                <span class="hist-meta">${h.count}片段 · ${fmtSize(h.size)}</span>
              </div>`).join("")}
          </div>
        </div>` : ""}
      </div>
    </div>`;
}

function fmtSize(bytes) {
  if (!bytes) return "0";
  const mb = bytes / 1048576;
  if (mb >= 1024) return (mb / 1024).toFixed(2) + " GB";
  return mb.toFixed(1) + " MB";
}

function playHist(i) {
  const h = stitchHist[i];
  if (!h) return;
  const v = $(".final-player");
  if (v) {
    v.src = `/api/final_video?pid=${encodeURIComponent(current.id)}&filename=${encodeURIComponent(h.filename)}`;
    v.play().catch(() => {});
  }
  $$(".hist-row").forEach((r, k) => r.classList.toggle("cur", k === i));
  const meta = $(".player-meta");
  if (meta) meta.innerHTML =
    `<span>${esc(h.filename)}</span><span class="dim sm">${fmtSize(h.size)} · ${h.count} 片段</span>`;
}

function openFinalFull(filename) {
  $("#modalTitle").textContent = "成品预览";
  $("#modalBody").innerHTML = `
    <video controls autoplay style="width:100%;border-radius:10px;background:#000"
      src="/api/final_video?pid=${encodeURIComponent(current.id)}&filename=${encodeURIComponent(filename)}"></video>`;
  $("#modal").classList.remove("hidden");
}

async function stitchNow() {
  const all = (segData && segData.groups) || [];
  const ready = all.filter(g => g.status === "done" || g.status === "qc_failed");
  const target = selected.size ? ready.filter(g => selected.has(g.id)) : ready;
  const blocks = target.map(g => g.id);
  const res = $("#stitchResult");
  if (res) res.innerHTML = `<span class="dim">合成中…（片段较多时需要几分钟）</span>`;
  try {
    const r = await fetch(`/api/projects/${current.id}/stitch`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ blocks }),
    });
    const j = await r.json();
    if (j.ok) {
      if (res) res.innerHTML = `✓ 合成完成（${blocks.length} 片段）`;
      await loadStitchHistory();
      renderExport();
      toast("合成完成，可在右侧预览");
    } else {
      if (res) res.textContent = "失败: " + (j.detail || "");
    }
  } catch (e) {
    if (res) res.textContent = "失败: " + e.message;
  }
}

// ══════════ 删除 / 回收站 ══════════
async function askDelete(pid, title) {
  const choice = await dialog({
    title: "删除项目",
    html: `<p>确认把项目 <b>${esc(title)}</b> 移入回收站？</p>
      <label class="dlg-ck"><input type="checkbox" id="ckPurgeVideos">
        同时把该项目生成的所有视频文件移入回收站</label>
      <p class="dim sm">移入回收站后可在回收站恢复；永久删除才会真正清理磁盘。</p>`,
    buttons: [{ label: "取消", value: null }, { label: "移入回收站", value: 1, primary: true }],
  });
  if (!choice) return;
  const purge = $("#ckPurgeVideos") && $("#ckPurgeVideos").checked ? 1 : 0;
  try {
    const r = await fetch(`/api/projects/${pid}?purge_videos=${purge}`, { method: "DELETE" });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.status);
    if (current && current.id === pid) {
      current = null; segData = null;
      $("#detail").classList.add("hidden");
      $("#empty").classList.remove("hidden");
    }
    await loadProjects();
    toast(`已移入回收站${j.video_count ? "（含 " + j.video_count + " 个视频）" : ""}`);
  } catch (e) { alert("删除失败: " + e.message); }
}

async function openTrash() {
  const r = await fetch("/api/trash").then(r => r.json());
  const items = r.items || [];
  const html = items.length ? `
    <div class="trash-head">
      <span>共 ${items.length} 项</span>
      <button class="danger sm-btn" onclick="emptyTrash()">清空回收站</button>
    </div>
    <div class="trash-list">
      ${items.map(t => `
        <div class="trash-row">
          <div class="tr-info">
            <b>${esc(t.title || t.pid)}</b>
            <span class="dim sm">${esc(t.deleted_at_str || "")}</span>
            ${t.video_count ? `<span class="tag warn">含 ${t.video_count} 视频</span>` : ""}
          </div>
          <div class="tr-actions">
            <button class="sm-btn" onclick="restoreTrash('${t.tid}')">恢复</button>
            <button class="sm-btn danger" onclick="purgeTrash('${t.tid}')">永久删除</button>
          </div>
        </div>`).join("")}
    </div>`
    : `<p class="dim">回收站是空的</p>`;
  dialog({ title: "回收站", html, buttons: [{ label: "关闭", value: 1 }] });
}

async function restoreTrash(tid) {
  try {
    const r = await fetch(`/api/trash/${tid}/restore`, { method: "POST" });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.status);
    toast(`已恢复${j.videos_restored ? "（含 " + j.videos_restored + " 个视频）" : ""}`);
    closeModal(); await loadProjects();
  } catch (e) { alert("恢复失败: " + e.message); }
}
async function purgeTrash(tid) {
  const ok = await dialog({
    title: "永久删除",
    html: `<p class="warn">此操作不可撤销，项目和其中的视频文件都会被删除。</p>`,
    buttons: [{ label: "取消", value: null }, { label: "永久删除", value: 1, primary: true }],
  });
  if (!ok) return;
  try {
    const r = await fetch(`/api/trash/${tid}`, { method: "DELETE" });
    if (!r.ok) throw new Error((await r.json()).detail);
    toast("已永久删除"); closeModal(); openTrash();
  } catch (e) { alert("删除失败: " + e.message); }
}
async function emptyTrash() {
  const ok = await dialog({
    title: "清空回收站",
    html: `<p class="warn">回收站内所有项目及视频都会被永久删除，不可撤销。</p>`,
    buttons: [{ label: "取消", value: null }, { label: "清空", value: 1, primary: true }],
  });
  if (!ok) return;
  try {
    const r = await fetch("/api/trash/empty", { method: "POST" });
    toast(`已清空 ${(await r.json()).purged} 项`);
    closeModal();
  } catch (e) { alert("清空失败: " + e.message); }
}

// ── 通用对话框 / toast ──
function dialog({ title, html, buttons }) {
  return new Promise(resolve => {
    $("#modalTitle").textContent = title;
    $("#modalBody").innerHTML = html + `<div class="dlg-btns">${buttons.map((b, i) =>
      `<button data-i="${i}" class="${b.primary ? "primary" : ""}">${b.label}</button>`).join("")}</div>`;
    $("#modal").classList.remove("hidden");
    $$("#modalBody .dlg-btns button").forEach(btn => btn.onclick = () => {
      const v = buttons[+btn.dataset.i].value;
      closeModal(); resolve(v);
    });
  });
}
function toast(msg) {
  let el = $("#toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "toast";
    el.className = "toast";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.add("show");
  // 屏幕阅读器播报
  const live = $("#liveRegion");
  if (live) live.textContent = msg;
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), 2600);
}

// ── init ──
applyPaneState();
refreshComfy();
loadProjects(true).catch(() => toast("项目列表暂时无法读取"));
schedulePoll();
