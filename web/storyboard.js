/* 分镜墙：查看镜头与批量勾选是两个独立的操作。 */
const wallPhone = matchMedia("(max-width: 760px)");
let inspectedId = null;
let wallStructure = "";
let wallTiles = new Map();
let wallShots = new Map();
let sheetOpen = false;

function resetWall() {
  inspectedId = null;
  wallStructure = "";
  wallTiles.clear();
  wallShots.clear();
}

function videoLabel(no) {
  return no ? "视频 " + String(no).padStart(2, "0") : "未分组视频";
}

function shotTitle(g) {
  return g.desc || g.title || g.id;
}

function shotNumber(g) {
  return g.shot_nos?.length ? "镜头 " + g.shot_nos.join("+") : g.id;
}

function shotTile(g) {
  return `<article class="shot-tile" data-gid="${esc(g.id)}">
    <button type="button" class="shot-open" aria-controls="shotInspector">
      <span class="shot-cover">
        <span class="shot-placeholder"><span class="frame-mark">${esc(g.id)}</span>
          <small class="cover-kind">暂无参考图</small></span>
        <span class="cover-caption"></span>
      </span>
      <span class="shot-caption">
        <span class="shot-number"></span><strong class="shot-title"></strong><span class="shot-state"></span>
      </span>
    </button>
    <label class="shot-check-label" title="加入或移出批量选择">
      <input type="checkbox" class="shot-check" aria-label="勾选镜头 ${esc(g.id)}">
    </label>
  </article>`;
}

function renderGroup(video) {
  const no = video.video_no;
  const closed = collapsed.has(no);
  return `<section class="wall-group ${video.shots.length === 1 ? "is-single" : ""}" data-video="${no}">
    <header><h3><button type="button" class="wall-group-toggle" aria-expanded="${!closed}"
      aria-controls="wall-group-${no}">${videoLabel(no)} <small></small></button></h3></header>
    <div id="wall-group-${no}" class="shot-grid" ${closed ? "hidden" : ""}>
      ${video.shots.map(shotTile).join("")}
    </div></section>`;
}

function mountWall(board, videos) {
  board.innerHTML = `<div class="wall-board">
    <div class="wall-toolbar">
      <label class="wall-video-picker"><span class="sr-only">跳转视频</span>
        <select id="wallVideo"><option value="">跳转视频</option>
          ${videos.map(v => `<option value="${v.video_no}">${videoLabel(v.video_no)} · ${v.shots.length} 镜</option>`).join("")}
        </select>
      </label>
      <span class="wall-summary"></span>
      <div class="wall-batch"><details><summary id="selInfo">批量选择</summary>
        <div class="wall-batch-menu">
          <button type="button" onclick="selectAll()">全选镜头</button>
          <button type="button" onclick="selectPending()">仅选待生成</button>
          <button type="button" onclick="selectNone()">清空选择</button>
          <button type="button" id="collapseAllBtn" onclick="toggleWallGroups()">折叠全部视频</button>
          <small class="wall-selection-stats"></small>
        </div></details>
        <button type="button" class="go-run" id="boardRunBtn" onclick="runFromBoard()">生成待跑镜头</button>
      </div>
    </div>
    <div class="wall-layout">
      <div class="wall-main">${videos.map(renderGroup).join("")}</div>
      <button type="button" class="wall-scrim" tabindex="-1" aria-hidden="true" hidden></button>
      <aside id="shotInspector" class="shot-inspector" aria-labelledby="wallDetailTitle">
        <div class="inspector-head"><div><small class="wall-status"></small><h2 id="wallDetailTitle"></h2></div>
          <button type="button" class="inspector-close" aria-label="关闭镜头详情">关闭</button>
        </div><div class="inspector-body"></div>
      </aside>
    </div></div>`;
  wallTiles = new Map($$(".shot-tile", board).map(tile => [tile.dataset.gid, tile]));
}

function renderBoard() {
  const board = $("#tab-board");
  const videos = segData?.videos || [];
  const groups = segData?.groups || [];
  if (!groups.length) {
    closeWallInspector(false);
    resetWall();
    board.innerHTML = segData ? '<p class="dim">这份分镜表还没有镜头。</p>' : '<p class="dim">正在读取镜头…</p>';
    return;
  }
  wallShots = new Map(groups.map(g => [g.id, g]));
  const structure = JSON.stringify(videos.map(v => [v.video_no, v.shots.map(s => s.id)]));
  if (structure !== wallStructure || !board.querySelector(".wall-board")) {
    closeWallInspector(false);
    for (const id of selected) if (!wallShots.has(id)) selected.delete(id);
    if (!wallShots.has(inspectedId)) inspectedId = groups[0].id;
    mountWall(board, videos);
    wallStructure = structure;
    exportNeedsRender = true;
  }
  for (const g of groups) {
    const tile = wallTiles.get(g.id);
    if (tile) refreshTile(tile, g);
  }
  $$(".wall-group-toggle small", board).forEach((label, index) => {
    const v = videos[index];
    setWallText(label, `${v.shots.length} 镜 · ${v.done_count} 已生成`);
  });
  renderWallInspector();
  updateWallSummary();
  updateSelInfo();
  refreshBoardRunBtn();
}

function setWallText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

function refreshTile(tile, g) {
  const coverFiles = [...new Set((g.images || []).map(im => im.file).filter(Boolean))];
  const key = JSON.stringify([g.status, g.progress?.pct, shotTitle(g), g.shot_nos, g.seconds, coverFiles]);
  if (tile.dataset.content !== key) {
    tile.dataset.content = key;
    const status = stClass(g.status);
    tile.classList.toggle("is-running", status === "run");
    const label = status === "run" && g.progress?.pct != null
      ? `${stLabel(g.status)} ${g.progress.pct}%` : stLabel(g.status);
    const state = $(".shot-state", tile);
    state.className = "shot-state " + status;
    state.textContent = label;
    $(".shot-number", tile).textContent = shotNumber(g);
    $(".shot-title", tile).textContent = shotTitle(g);
    $(".shot-open", tile).title = shotTitle(g);
    $(".cover-caption", tile).textContent = g.seconds == null ? "时长待定" : g.seconds + " 秒";
    updateCover(tile, coverFiles);
    exportNeedsRender = true;
  }
  markTile(tile, g.id);
}

function updateCover(tile, files) {
  const cover = $(".shot-cover", tile);
  const key = JSON.stringify([current.id, current.asset_revision, files]);
  if (cover.dataset.files === key) return;
  cover.dataset.files = key;
  cover.querySelector("img")?.remove();
  const placeholder = $(".shot-placeholder", cover);
  placeholder.hidden = false;
  $(".cover-kind", cover).textContent = files.length ? "载入参考图" : "暂无参考图";
  if (!files.length) return;
  const img = document.createElement("img");
  img.alt = "";
  img.loading = "lazy";
  img.decoding = "async";
  let index = 0;
  const source = () => assetThumbUrl(files[index]);
  img.onload = () => { if (img.parentNode === cover) placeholder.hidden = true; };
  img.onerror = () => {
    if (img.parentNode !== cover) return;
    if (++index < files.length) img.src = source();
    else {
      img.remove();
      $(".cover-kind", cover).textContent = "参考图不可用";
    }
  };
  cover.insertBefore(img, $(".cover-caption", cover));
  img.src = source();
}

function markTile(tile, id) {
  const active = id === inspectedId;
  tile.classList.toggle("is-current", active);
  $(".shot-open", tile).setAttribute("aria-pressed", String(active));
  tile.classList.toggle("is-checked", selected.has(id));
  $(".shot-check", tile).checked = selected.has(id);
}

function renderWallInspector() {
  const g = wallShots.get(inspectedId);
  if (!g) return;
  const inspector = $("#shotInspector");
  const body = $(".inspector-body", inspector);
  setWallText($("#wallDetailTitle"), shotTitle(g));
  setWallText($(".wall-status", inspector), `${videoLabel(g.video_no)} / ${shotNumber(g)} · ${g.id}`);
  const content = JSON.stringify([g.id, g.prompt, g.negative, g.images]);
  if (body.dataset.content !== content) {
    const changedShot = body.dataset.gid !== g.id;
    body.dataset.content = content;
    body.dataset.gid = g.id;
    body.innerHTML = shotDetails(g);
    if (changedShot) body.scrollTop = 0;
  }
  const qc = g.qc || {};
  const reasons = [...(qc.reasons || []), g.error].filter(Boolean);
  const pct = Math.max(0, Math.min(100, Number(g.progress?.pct) || 0));
  const status = $(".inspector-status", body);
  const statusKey = JSON.stringify([g.status, g.seconds, g.continuity, qc, g.error, g.progress]);
  if (status.dataset.key !== statusKey) {
    status.dataset.key = statusKey;
    status.innerHTML = `<div class="scard-h">
      <span class="tag ${stClass(g.status)}">${esc(stLabel(g.status))}</span>
      <span class="smeta-inline"><span>${esc(g.seconds ?? "—")} 秒</span><span>${g.continuity ? "接上段" : "硬切"}</span>
        ${qc.ok == null ? "" : `<span class="${qc.ok ? "ok" : "err"}">${qc.ok ? "质检合格" : "质检未通过"}</span>`}
        ${qc.voice == null ? "" : `<span>人声 ${esc(qc.voice)} 秒</span>`}</span></div>
      ${g.progress ? `<div class="progress" role="progressbar" aria-label="镜头进度" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${pct}%"></i></div>` : ""}
      ${reasons.length ? `<div class="sreason">${esc(reasons.join("；"))}</div>` : ""}`;
  }
  const clips = $(".inspector-segments", body);
  const segments = g.segments || [];
  const key = JSON.stringify(segments);
  if (clips.dataset.key !== key && !$$("video", clips).some(v => !v.paused)) {
    const wasClosed = clips.querySelector(".seggrid")?.dataset.open === "0";
    clips.dataset.key = key;
    clips.innerHTML = renderSegments(g, segments);
    if (wasClosed && segments.length) toggleAllSegs(g.id, $(".segbar-btn", clips));
  }
}

function updateWallSummary() {
  const groups = segData.groups;
  const pool = selected.size ? groups.filter(g => selected.has(g.id)) : groups;
  setWallText($(".wall-summary"), `${segData.videos.length} 个视频 · ${groups.length} 镜 · ${Number(groups.reduce((n,g) => n + (Number(g.seconds) || 0), 0).toFixed(1))} 秒`);
  const done = pool.filter(g => g.status === "done").length;
  const failed = pool.filter(g => ["error","qc_failed","timeout"].includes(g.status)).length;
  const passed = pool.filter(g => g.qc?.ok).length;
  setWallText($(".wall-selection-stats"), `${selected.size ? "已勾选" : "全部"} ${pool.length} 镜 · 完成 ${done} · 待生成 ${pool.length - done} · 失败 ${failed} · 质检通过 ${passed}`);
  setWallText($("#collapseAllBtn"), segData.videos.every(v => collapsed.has(v.video_no)) ? "展开全部视频" : "折叠全部视频");
}

function toggleSel(id, on) {
  if (!wallShots.has(id)) return;
  if (on) selected.add(id); else selected.delete(id);
  markTile(wallTiles.get(id), id);
  updateWallSummary();
  onSelectionChanged();
}

function applySelection() {
  wallTiles.forEach(markTile);
  updateWallSummary();
  onSelectionChanged();
}

function expandWallGroup(group, expand) {
  const no = Number(group.dataset.video);
  if (expand) collapsed.delete(no); else collapsed.add(no);
  $(".shot-grid", group).hidden = !expand;
  $(".wall-group-toggle", group).setAttribute("aria-expanded", String(expand));
}

function toggleWallGroups() {
  const groups = $$(".wall-group");
  const expand = groups.every(group => $(".shot-grid", group).hidden);
  groups.forEach(group => expandWallGroup(group, expand));
  updateWallSummary();
}

function showShot(id, openSheet) {
  const old = inspectedId;
  inspectedId = id;
  if (wallTiles.has(old)) markTile(wallTiles.get(old), old);
  markTile(wallTiles.get(id), id);
  renderWallInspector();
  if (openSheet && wallPhone.matches) {
    sheetOpen = true;
    setSheetMode(true);
    $(".inspector-close").focus({ preventScroll: true });
  }
}

function setSheetMode(open) {
  const panel = $("#shotInspector");
  if (!panel) return;
  panel.classList.toggle("is-open", open);
  if (open) {
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
  } else {
    panel.removeAttribute("role");
    panel.removeAttribute("aria-modal");
  }
  $(".wall-scrim").hidden = !open;
  for (const el of $$(".wall-main, .wall-toolbar, #projectPane, #paneRail, .detail-head, .tabs, body > header")) el.inert = open;
  document.body.classList.toggle("wall-sheet-open", open);
}

function closeWallInspector(restoreFocus = true) {
  if (!sheetOpen) return;
  sheetOpen = false;
  setSheetMode(false);
  if (restoreFocus) wallTiles.get(inspectedId)?.querySelector(".shot-open")?.focus({ preventScroll: true });
}

wallPhone.addEventListener("change", () => { if (!wallPhone.matches) closeWallInspector(); });
const wallPanel = document.getElementById("tab-board");
wallPanel.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.matches(".shot-open")) showShot(button.closest(".shot-tile").dataset.gid, true);
  if (button.matches(".wall-scrim, .inspector-close")) closeWallInspector();
  if (button.matches(".wall-group-toggle")) {
    expandWallGroup(button.closest(".wall-group"), button.getAttribute("aria-expanded") !== "true");
    updateWallSummary();
  }
  if (button.closest(".wall-batch-menu")) {
    const details = button.closest("details");
    details.open = false;
    details.querySelector("summary").focus();
  }
});
wallPanel.addEventListener("change", event => {
  const control = event.target;
  if (control.matches(".shot-check")) toggleSel(control.closest(".shot-tile").dataset.gid, control.checked);
  if (control.id === "wallVideo" && control.value) {
    const group = document.getElementById("wall-group-" + control.value).closest(".wall-group");
    expandWallGroup(group, true);
    updateWallSummary();
    control.value = "";
    const tile = group.querySelector(".shot-tile");
    if (tile) showShot(tile.dataset.gid, false);
    group.querySelector(".wall-group-toggle").focus({ preventScroll: true });
    group.scrollIntoView({block:"start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
  }
});
document.addEventListener("keydown", event => {
  if (!sheetOpen) return;
  const modal = document.getElementById("modal");
  const nested = !modal.classList.contains("hidden");
  if (event.key === "Escape") {
    event.preventDefault();
    if (nested) {
      closeModal();
      $(".inspector-close").focus();
    } else closeWallInspector();
  }
  if (event.key !== "Tab") return;
  const controls = $$("button:not(:disabled), input:not(:disabled), a[href], select, [tabindex='0'], video[controls]",
    nested ? modal : $("#shotInspector")).filter(el => el.getClientRects().length);
  if (!controls.length) return;
  const at = controls.indexOf(document.activeElement);
  if (at === -1 || (event.shiftKey ? at === 0 : at === controls.length - 1)) {
    event.preventDefault();
    controls[event.shiftKey ? controls.length - 1 : 0].focus();
  }
});
