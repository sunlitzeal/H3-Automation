/* 分镜墙（移植自 storyboard.js）：查看镜头与批量勾选是两个独立的操作 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../App";
import { useUI } from "../ui";
import { stLabel, stClass, videoLabel, shotTitle, shotNumber, KIND_LABEL, KIND_ORDER } from "../api";

const filters = {
  all: "全部", waiting: "待生成", running: "生成中", done: "已完成",
  issue: "异常", missing: "缺挂图",
};
const emptyList = [];

function shotStatus(shot) {
  if (["error", "qc_failed", "timeout"].includes(shot.status)) return "issue";
  if (["running", "sampling"].includes(shot.status)) return "running";
  return shot.status === "done" ? "done" : "waiting";
}

function searchText(shot) {
  return [
    shot.id, shot.title, shot.desc, videoLabel(shot.video_no), shotNumber(shot),
    shot.prompt, shot.negative, shot.error, ...(shot.qc?.reasons || []),
    ...(shot.images || []).flatMap(image => [image.name, image.file]),
  ].filter(Boolean).join("\n").normalize("NFKC").toLowerCase().replace(/[ \t]+/g, "");
}

function filterShots(videos, query, filter) {
  const terms = query.normalize("NFKC").toLowerCase().trim().split(/\s+/).filter(Boolean);
  const counts = Object.fromEntries(Object.keys(filters).map(key => [key, 0]));
  const matches = [];
  const visibleVideos = [];
  for (const video of videos) {
    const shots = video.shots.filter(shot => {
      if (terms.length) {
        const text = searchText(shot);
        if (!terms.every(term => text.includes(term))) return false;
      }
      const status = shotStatus(shot);
      const missing = shot.images?.some(image => !image.file);
      counts.all++;
      counts[status]++;
      if (missing) counts.missing++;
      return filter === "all" || status === filter || (filter === "missing" && missing);
    });
    if (shots.length) {
      visibleVideos.push({ video, shots });
      matches.push(...shots);
    }
  }
  return { counts, visibleVideos, matches, ids: matches.map(shot => shot.id) };
}

export function BoardWall() {
  const { current } = useApp();
  return <ProjectWall key={current?.id} />;
}

function ProjectWall() {
  const {
    segData, current, selected, collapsed, inspectedId, sheetOpen,
    setInspectedId, setSelected, showShot, closeInspector,
    selectAll, selectNone, selectPending, toggleGroup, toggleWallGroups,
    runFromBoard,
  } = useApp();

  const videos = segData?.videos || emptyList;
  const groups = segData?.groups || emptyList;
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [closedMatches, setClosedMatches] = useState(() => new Set());
  const filtered = Boolean(query.trim()) || filter !== "all";
  const { counts, visibleVideos, matches, ids } = useMemo(
    () => filterShots(videos, query, filter), [videos, query, filter]
  );
  const inspected = matches.find(shot => shot.id === inspectedId) || matches[0];
  const position = inspected ? ids.indexOf(inspected.id) : -1;
  const outsideCount = selected.size - ids.filter(id => selected.has(id)).length;
  const searchRef = useRef(null);
  const batchRef = useRef(null);
  const inspBodyRef = useRef(null);

  // 镜头被删除时移除失效的勾选，筛选不会影响项目勾选。
  const structure = JSON.stringify(videos.map(v => [v.video_no, v.shots.map(s => s.id)]));
  const prevStructure = useRef(null);
  useEffect(() => {
    if (!groups.length) return;
    if (structure !== prevStructure.current) {
      prevStructure.current = structure;
      const ids = new Set(groups.map(g => g.id));
      setSelected(prev => {
        const nx = new Set([...prev].filter(id => ids.has(id)));
        return nx.size !== prev.size ? nx : prev;
      });
    }
  }, [structure]);

  useEffect(() => {
    if (inspected && inspected.id !== inspectedId) setInspectedId(inspected.id);
    if (!inspected && sheetOpen) {
      closeInspector(false);
      requestAnimationFrame(() => searchRef.current?.focus());
    }
  }, [inspected?.id, inspectedId, sheetOpen]);

  // 详情切换镜头时回到顶部
  useEffect(() => {
    if (inspBodyRef.current) inspBodyRef.current.scrollTop = 0;
  }, [inspectedId]);

  if (!groups.length) {
    return <p className="dim">{segData ? "这份分镜表还没有镜头。" : "正在读取镜头…"}</p>;
  }

  // 工具条文案
  const pool = selected.size ? groups.filter(g => selected.has(g.id)) : groups;
  const done = pool.filter(g => g.status === "done").length;
  const failed = pool.filter(g => ["error", "qc_failed", "timeout"].includes(g.status)).length;
  const passed = pool.filter(g => g.qc?.ok).length;
  const summary = `${videos.length} 个视频 · ${groups.length} 镜 · ${Number(groups.reduce((n, g) => n + (Number(g.seconds) || 0), 0).toFixed(1))} 秒`;
  const selStats = `${selected.size ? "已勾选" : "全部"} ${pool.length} 镜 · 完成 ${done} · 待生成 ${pool.length - done} · 失败 ${failed} · 质检通过 ${passed}`;
  const closed = filtered ? closedMatches : collapsed;
  const allClosed = visibleVideos.every(({ video }) => closed.has(video.video_no));
  const collapseAllTxt = (allClosed ? "展开" : "折叠") + (filtered ? "筛选内视频" : "全部视频");
  const selInfo = selected.size ? `已勾选 ${selected.size} 镜` : "批量选择";

  const pending = groups.filter(g => g.status !== "done");
  const running = current?.running;
  const n = selected.size || (filtered ? 0 : pending.length);
  const runBtn = running ? "生成中…"
    : selected.size ? `▶ 生成选中（${n} 镜）`
    : filtered ? "勾选镜头后生成" : `▶ 生成待跑（${n} 镜）`;

  const changeFilters = (text, status) => {
    setQuery(text);
    setFilter(status);
    setClosedMatches(new Set());
  };
  const resetFilters = () => {
    changeFilters("", "all");
    searchRef.current?.focus();
  };
  const expandGroup = (no, expand) => {
    if (!filtered) { toggleGroup(no, expand); return; }
    setClosedMatches(prev => {
      const next = new Set(prev);
      if (expand ?? prev.has(no)) next.delete(no);
      else next.add(no);
      return next;
    });
  };
  const toggleVisibleGroups = () => {
    if (!filtered) { toggleWallGroups(); return; }
    setClosedMatches(new Set(allClosed ? [] : visibleVideos.map(({ video }) => video.video_no)));
  };
  const step = delta => {
    const next = matches[position + delta];
    if (!next) return;
    expandGroup(next.video_no, true);
    showShot(next.id, false);
    if (!sheetOpen) requestAnimationFrame(() =>
      document.querySelector(`.shot-tile[data-gid="${CSS.escape(String(next.id))}"]`)
        ?.scrollIntoView({ block: "nearest" }));
  };

  const closeBatchMenu = e => {
    const btn = e.target.closest("button");
    if (!btn) return;
    const details = batchRef.current;
    if (details) { details.open = false; details.querySelector("summary")?.focus(); }
  };

  const onJumpVideo = e => {
    const val = e.target.value;
    if (!val) return;
    const no = Number(val);
    expandGroup(no, true);
    e.target.value = "";
    // 等 React 提交展开后的 DOM 再定位（原版为同步 DOM 操作）
    requestAnimationFrame(() => {
      const groupEl = document.getElementById("wall-group-" + val)?.closest(".wall-group");
      const tile = groupEl?.querySelector(".shot-tile");
      if (tile?.dataset.gid) showShot(tile.dataset.gid, false);
      groupEl?.querySelector(".wall-group-toggle")?.focus({ preventScroll: true });
      groupEl?.scrollIntoView({
        block: "start",
        behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
      });
    });
  };

  return (
    <div className="wall-board">
      <div className="wall-toolbar">
        <label className="wall-search-label">
          <span className="sr-only">搜索镜号、描述、提示词、挂图或异常原因</span>
          <input id="wallSearch" type="search" ref={searchRef} value={query} autoComplete="off"
                 placeholder="搜索镜号、描述、挂图…" onChange={e => changeFilters(e.target.value, filter)} />
        </label>
        <label className="wall-video-picker"><span className="sr-only">跳转视频</span>
          <select id="wallVideo" defaultValue="" onChange={onJumpVideo}>
            <option value="">跳转视频</option>
            {visibleVideos.map(({ video, shots }) => (
              <option key={video.video_no} value={video.video_no}>
                {videoLabel(video.video_no)} · {shots.length} 镜
              </option>
            ))}
          </select>
        </label>
        <span className="wall-summary">{summary}</span>
        <div className="wall-batch">
          <details ref={batchRef}>
            <summary id="selInfo">{selInfo}</summary>
            <div className="wall-batch-menu" onClick={closeBatchMenu}>
              {filtered && <button type="button" id="selectWallResults" disabled={!ids.length}
                  onClick={() => setSelected(new Set(ids))}>仅勾选筛选结果（{ids.length} 镜）</button>}
              <button type="button" onClick={selectAll}>全选整个项目</button>
              <button type="button" onClick={selectPending}>勾选项目全部待跑镜头</button>
              <button type="button" onClick={selectNone}>清空选择</button>
              <button type="button" id="collapseAllBtn" disabled={!visibleVideos.length}
                      onClick={toggleVisibleGroups}>{collapseAllTxt}</button>
              <small className="wall-selection-stats">{selStats}</small>
            </div>
          </details>
          <button type="button" className="go-run" id="boardRunBtn"
                  onClick={() => runFromBoard({ visibleIds: filtered ? ids : null })}
                  disabled={running || n === 0}>{runBtn}</button>
        </div>
        <div className="wall-filterbar">
          <div className="wall-filters" role="group" aria-label="筛选镜头">
            {Object.entries(filters).map(([key, label]) => (
              <button type="button" key={key} className="wall-filter" data-wall-filter={key}
                      aria-pressed={filter === key} aria-label={`${label}，${counts[key]} 镜`}
                      title={key === "missing" ? "有挂图槽位尚未匹配文件" : undefined}
                      onClick={() => changeFilters(query, key)}>
                {label} <span className="filter-count" aria-hidden="true">{counts[key]}</span>
              </button>
            ))}
          </div>
          <div className="wall-result-info">
            <span id="wallResultCount" role="status">{filtered &&
              `显示 ${ids.length} / ${groups.length} 镜${outsideCount ? ` · 筛选外已勾选 ${outsideCount} 镜` : ""}`}</span>
            <button type="button" id="wallReset" data-clear-filters="" hidden={!filtered}
                    onClick={resetFilters}>清除筛选</button>
          </div>
        </div>
      </div>
      <div className={"wall-layout" + (filtered ? " is-filtered" : "")}>
        <div className="wall-main">
          {visibleVideos.map(({ video, shots }) =>
            <WallGroup key={video.video_no} video={video} shots={shots} filtered={filtered}
                       closed={closed.has(video.video_no)} toggleGroup={expandGroup} />)}
          <div className="wall-empty" hidden={Boolean(ids.length)}>
            <strong>没有符合条件的镜头</strong>
            <button type="button" data-clear-filters="" onClick={resetFilters}>查看全部镜头</button>
          </div>
        </div>
        <button type="button" className="wall-scrim" tabIndex={-1} aria-hidden="true"
                hidden={!sheetOpen} onClick={() => closeInspector()} />
        <aside id="shotInspector" hidden={!inspected}
               className={"shot-inspector" + (sheetOpen ? " is-open" : "")}
               role={sheetOpen ? "dialog" : undefined}
               aria-modal={sheetOpen ? "true" : undefined}
               aria-labelledby="wallDetailTitle">
          <div className="inspector-head">
            <div>
              <small className="wall-status">
                {inspected ? `${videoLabel(inspected.video_no)} / ${shotNumber(inspected)} · ${inspected.id}` : ""}
              </small>
              <h2 id="wallDetailTitle">{inspected ? shotTitle(inspected) : ""}</h2>
            </div>
            <button type="button" className="inspector-close" aria-label="关闭镜头详情"
                    onClick={() => closeInspector()}>关闭</button>
          </div>
          <nav className="shot-navigation" aria-label="按分镜顺序查看">
            <button type="button" className="shot-step" data-step="-1" disabled={position <= 0}
                    onClick={() => step(-1)}>上一镜</button>
            <span className="shot-position">{position + 1} / {ids.length}</span>
            <button type="button" className="shot-step" data-step="1" disabled={position >= ids.length - 1}
                    onClick={() => step(1)}>下一镜</button>
          </nav>
          <div className="inspector-body" ref={inspBodyRef}>
            {inspected ? <ShotInspector g={inspected} /> : null}
          </div>
        </aside>
      </div>
    </div>
  );
}

function WallGroup({ video, shots, filtered, closed, toggleGroup }) {
  return (
    <section className={"wall-group" + (video.shots.length === 1 ? " is-single" : "")}
             data-video={video.video_no}>
      <header>
        <h3>
          <button type="button" className="wall-group-toggle"
                  aria-expanded={!closed} aria-controls={"wall-group-" + video.video_no}
                  onClick={() => toggleGroup(video.video_no)}>
            {videoLabel(video.video_no)} <small>{filtered ? `${shots.length} / ${video.shots.length} 镜`
              : `${video.shots.length} 镜 · ${video.done_count} 已生成`}</small>
          </button>
        </h3>
      </header>
      <div id={"wall-group-" + video.video_no} className="shot-grid" hidden={closed}>
        {shots.map(s => <ShotTile key={s.id} g={s} />)}
      </div>
    </section>
  );
}

function ShotTile({ g }) {
  const { current, access, selected, inspectedId, showShot, toggleSel, runFromBoard } = useApp();
  const coverFiles = [...new Set((g.images || []).map(im => im.file).filter(Boolean))];
  const status = stClass(g.status);
  const isRunning = status === "run";
  const stateLabel = isRunning && g.progress?.pct != null
    ? `${stLabel(g.status)} ${g.progress.pct}%` : stLabel(g.status);
  const active = g.id === inspectedId;
  const checked = selected.has(g.id);
  const cls = "shot-tile" + (isRunning ? " is-running" : "")
    + (active ? " is-current" : "") + (checked ? " is-checked" : "");
  return (
    <article className={cls} data-gid={g.id}>
      <button type="button" className="shot-open" aria-controls="shotInspector"
              aria-pressed={active} title={shotTitle(g)}
              onClick={() => showShot(g.id, true)}>
        <span className="shot-cover">
          <ShotCover g={g} files={coverFiles} />
          <span className="cover-caption">
            {g.seconds == null ? "时长待定" : Number(g.seconds.toFixed(2)) + " 秒"}
          </span>
        </span>
        <span className="shot-caption">
          <span className="shot-number">{shotNumber(g)}</span>
          <strong className="shot-title">{shotTitle(g)}</strong>
          <span className={"shot-state " + status}>{stateLabel}</span>
        </span>
      </button>
      <label className="shot-check-label" title="加入或移出批量选择">
        <input type="checkbox" className="shot-check" aria-label={"勾选镜头 " + g.id}
               checked={checked} onChange={e => toggleSel(g.id, e.target.checked)} />
      </label>
      {access.can_write && (
        <button type="button" className="mini-btn shot-run-single" disabled={current.running}
                aria-label={`生成本镜 ${g.id}`}
                title={current.running ? "当前批次结束后可单独生成" : undefined}
                onClick={() => runFromBoard({ shotId: g.id })}>
          {g.status === "done" ? "重跑本镜" : "生成本镜"}
        </button>
      )}
    </article>
  );
}

/* 封面图：多文件回退链（onerror 换下一个），保留原占位/文案逻辑 */
function ShotCover({ g, files }) {
  const { current, thumbUrl } = useApp();
  const rev = current?.asset_revision ?? "";
  const key = (current?.id || "") + "|" + rev + "|" + files.join("|");
  const [state, setState] = useState({ idx: 0, ok: false, fail: false });
  useEffect(() => setState({ idx: 0, ok: false, fail: false }), [key]);

  if (!files.length || state.fail) {
    return (
      <span className="shot-placeholder">
        <span className="frame-mark">{g.id}</span>
        <small className="cover-kind">{state.fail ? "参考图不可用" : "暂无参考图"}</small>
      </span>
    );
  }
  return (
    <>
      <span className="shot-placeholder" hidden={state.ok}>
        <span className="frame-mark">{g.id}</span>
        <small className="cover-kind">载入参考图</small>
      </span>
      <img alt="" loading="lazy" decoding="async" src={thumbUrl(files[state.idx])}
           onLoad={() => setState(s => ({ ...s, ok: true }))}
           onError={() => {
             if (state.idx + 1 < files.length) setState(s => ({ idx: s.idx + 1, ok: false, fail: false }));
             else setState(s => ({ ...s, fail: true, ok: false }));
           }} />
    </>
  );
}

/* 镜头详情面板内容（原 shotDetails + renderWallInspector） */
function ShotInspector({ g }) {
  const generating = shotStatus(g) === "running";
  const qc = generating ? {} : (g.qc || {});
  const reasons = [...(qc.reasons || []), g.error].filter(Boolean);
  const pct = Math.max(0, Math.min(100, Number(g.progress?.pct) || 0));
  const imgs = g.images || [];
  return (
    <>
      <div className="inspector-status">
        <div className="scard-h">
          <span className={"tag " + stClass(g.status)}>{stLabel(g.status)}</span>
          <span className="smeta-inline">
            <span>{g.seconds == null ? "—" : Number(g.seconds.toFixed(2))} 秒</span>
            <span>{g.continuity ? "接上段" : "硬切"}</span>
            {generating ? <span className="dim">本轮生成完成后质检</span> : null}
            {qc.ok == null ? null : (
              <span className={qc.ok ? "ok" : "err"}>{qc.ok ? "质检合格" : "质检未通过"}</span>
            )}
            {qc.review ? <span className="warn">音频待听审</span> : null}
            {qc.speech ? <span className="ok">{qc.speech}</span> : null}
            {qc.voice == null ? null : <span>人声 {qc.voice} 秒</span>}
          </span>
        </div>
        {g.progress ? (
          <div className="progress" role="progressbar" aria-label="镜头进度"
               aria-valuenow={pct} aria-valuemin="0" aria-valuemax="100">
            <i style={{ width: pct + "%" }}></i>
          </div>
        ) : null}
        {reasons.length ? <div className="sreason">{reasons.join("；")}</div> : null}
      </div>

      {g.frame_count != null && <ShotDuration key={g.id} shot={g} />}

      <div className="scard-body">
        <div className="scard-left">
          <PromptBox kind="pos" g={g} />
          <PromptBox kind="neg" g={g} />
        </div>
        <div className="scard-right">
          <div className="simg-label">挂图（{imgs.length}）
            <span className="dim sm">点击查看</span></div>
          <div className="simgs">
            {imgs.length
              ? imgs.map(im => <ImgCard key={g.id + "_" + im.slot} g={g} im={im} />)
              : <span className="dim sm">无挂图</span>}
          </div>
        </div>
      </div>

      <div className="inspector-segments">
        {generating && g.segments?.length ? <p className="dim sm">以下为上一次生成的片段</p> : null}
        <SegGrid key={g.id} final={g.final} finishedAt={g.finished_at} generating={generating}
                 segs={g.segments || []} />
      </div>
    </>
  );
}

function ShotDuration({ shot }) {
  const { current, access, saveShotDuration, runFromBoard } = useApp();
  const { toast } = useUI();
  const [input, setInput] = useState(String(Number(shot.seconds.toFixed(2))));
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    setInput(String(Number(shot.seconds.toFixed(2))));
  }, [shot.seconds]);
  if (!access.can_write) return null;

  const seconds = Number(input);
  const valid = input !== "" && seconds > 0 && seconds <= 15;
  const changed = seconds !== Number(shot.seconds.toFixed(2));
  const disabled = current.running || saving;
  const save = async event => {
    event.preventDefault();
    if (!valid || !changed || disabled) return;
    setSaving(true);
    try {
      const actual = await saveShotDuration(shot.id, seconds);
      setInput(String(Number(actual.toFixed(2))));
      toast(`已保存本镜时长 ${actual.toFixed(2)} 秒`);
    } catch (error) {
      toast(error.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form aria-label="本镜时长" onSubmit={save}
          style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBlockEnd: 12 }}>
      <label className="sm">本镜时长（秒）{" "}
        <input id="shotDuration" className="num" style={{ width: "5.5rem" }} type="number"
               min="0.01" max="15" step="0.01" value={input} disabled={disabled}
               onChange={e => setInput(e.target.value)} />
      </label>
      <button type="submit" className="mini-btn" disabled={disabled || !changed || !valid}>保存</button>
      <button type="button" className="mini-btn" disabled={disabled || changed}
              onClick={() => runFromBoard({ shotId: shot.id })}>生成本镜</button>
    </form>
  );
}

/* 提示词框：展开/收起 + 复制 */
function PromptBox({ kind, g }) {
  const neg = kind === "neg";
  const rawPrompt = g.prompt || "";
  let pos = rawPrompt, negText = g.negative || "";
  const mneg = rawPrompt.match(/\n*负面提示词：\n([\s\S]*)$/);
  if (mneg) {
    negText = mneg[1].trim();
    pos = rawPrompt.slice(0, mneg.index).trim();
  }
  const text = neg ? negText : pos;
  const id = (neg ? "neg_" : "pos_") + g.id.replace(/[^A-Za-z0-9]/g, "_");
  const [clamped, setClamped] = useState(true);
  const { toast } = useApp();

  if (neg && !negText) return null;
  if (!neg && !pos) return <div className="dim sm">无提示词</div>;

  const copy = () =>
    navigator.clipboard.writeText(text).then(() => toast("已复制"), () => toast("复制失败"));

  return (
    <div className={"prompt-box" + (neg ? " neg" : "")}>
      <div className="pb-head">
        <span className={"pb-title" + (neg ? " neg" : "")}>{neg ? "负面提示词" : "分镜提示词"}</span>
        <button className="pb-btn" aria-expanded={!clamped} aria-controls={id}
                onClick={() => setClamped(c => !c)}>{clamped ? "展开全文" : "收起"}</button>
        {!neg ? <button className="pb-btn" onClick={copy}>复制</button> : null}
      </div>
      <div id={id} className={"pb-body" + (clamped ? " clamp" : "") + (neg ? " neg" : "")}>{text}</div>
    </div>
  );
}

/* 挂图卡片 */
function ImgCard({ g, im }) {
  const { thumbUrl, pickImage } = useApp();
  const [miss, setMiss] = useState(false);
  const activate = () => pickImage(g.id, im.slot, im.name, im.file || "");
  return (
    <div className={"imgcard" + (im.file && !miss ? "" : " miss")} role="button" tabIndex={0}
         aria-label={`槽${im.slot} ${im.name}，查看参考图`}
         title={`槽${im.slot} ${im.name}${im.file ? " → " + im.file : " （未匹配）"}\n查看参考图`}
         onClick={activate}
         onKeyDown={e => {
           if (e.key === "Enter" || e.key === " ") { e.preventDefault(); activate(); }
         }}>
      <div className="imgbox">
        {im.file && !miss ? (
          <img loading="lazy" width="86" height="86" src={thumbUrl(im.file)} alt={im.name}
               onError={() => setMiss(true)} />
        ) : <div className="imgph">?</div>}
        <span className="img-edit">✎</span>
      </div>
      <div className="imglabel">
        <span className="islot">槽{im.slot}</span>
        <span className="imname">{im.name}</span>
      </div>
    </div>
  );
}

/* 视频片段区（原 renderSegments + toggleAllSegs） */
function SegGrid({ final, finishedAt, generating, segs }) {
  const { playSegFull, toast } = useApp();
  const [open, setOpen] = useState(true);
  const gridRef = useRef(null);
  const prevOpen = useRef(true);

  useEffect(() => {
    if (open && !prevOpen.current) {
      gridRef.current?.querySelectorAll("video").forEach(v => {
        v.preload = "metadata";
        v.load();
      });
    }
    prevOpen.current = open;
  }, [open]);

  const isFinal = segment => final?.filename === segment.filename
    && (final?.subfolder || "") === (segment.subfolder || "");
  const clips = final?.filename && !segs.some(isFinal)
    ? [{ ...final, kind: "final" }, ...segs] : segs;
  if (!clips.length) return <div className="seg-empty dim sm">未生成视频片段</div>;

  const byKind = {};
  clips.forEach(s => (byKind[isFinal(s) ? "final" : s.kind] ??= []).push(s));

  const copySegName = name =>
    navigator.clipboard.writeText(name).then(() => toast("已复制：" + name), () => toast("复制失败"));

  const cards = [];
  KIND_ORDER.forEach(kind => {
    (byKind[kind] || []).forEach(s => {
      const idx = clips.indexOf(s) + 1;
      const name = s.filename || "";
      const latest = isFinal(s) && !generating;
      const label = latest ? "本镜最新成片" : KIND_LABEL[kind];
      const finished = latest && Number.isFinite(finishedAt) ? new Date(finishedAt * 1000) : null;
      const url = `/api/video?subfolder=${encodeURIComponent(s.subfolder || "")}&filename=${encodeURIComponent(name)}`;
      cards.push(
        <div className="segcard" key={kind + "#" + idx + name}>
          <div className="segcard-head">
            <span className={"segkind " + kind}>{label}</span>
            <span className="segidx">#{idx}</span>
            <span className="segname" title={name}>{name}</span>
          </div>
          {finished ? <time className="dim sm" dateTime={finished.toISOString()}>
            {finished.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}
          </time> : null}
          <video className="segvideo" controls preload="none" src={url}></video>
          <div className="segcard-foot">
            <a className="segtool" href={url} download={name}>⬇ 下载</a>
            <button className="segtool" onClick={() => copySegName(name)}>复制文件名</button>
            <button className="segtool" onClick={() => playSegFull(s, label)}>全屏</button>
          </div>
        </div>
      );
    });
  });

  return (
    <>
      <div className="segbar">
        <span className="segbar-title">视频片段（{clips.length}）</span>
        {KIND_ORDER.filter(k => byKind[k]).map(k => (
          <span key={k} className={"segpill " + k}>{KIND_LABEL[k]} {byKind[k].length}</span>
        ))}
        <button className="segbar-btn" onClick={() => setOpen(o => !o)}>
          {open ? "收起片段" : "展开片段"}
        </button>
      </div>
      <div className={"seggrid" + (open ? " expanded" : "")} data-open={open ? "1" : "0"} ref={gridRef}>
        {cards}
      </div>
    </>
  );
}
