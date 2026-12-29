/* 项目侧栏 + 折叠后的图标条（含右侧小圆点） */
import { useState } from "react";
import { useApp } from "../App";
import { stLabel } from "../api";
import { ImportTask } from "./ImportTask";

export function ProjectPane() {
  const {
    projects, current, pendingPid, segData, importing,
    onFilePicked, askDelete, loadProjectIfNeeded, openTrash,
    paneCollapsed, setPaneCollapsed, access, automaticImport, importLabel, importTasks,
  } = useApp();

  const act = pendingPid || (current && current.id);
  const [query, setQuery] = useState("");
  const [expanded, setExpanded] = useState({});
  const needle = query.trim().toLowerCase();
  const groups = new Map();
  for (const project of [...projects].sort((a, b) => (b.created || 0) - (a.created || 0))) {
    const date = project.created && new Date(project.created * 1000);
    const stamp = date && Number.isFinite(date.getTime())
      ? [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-")
      : "日期未知";
    if (needle && ![project.title, project.id, stamp].some(value => String(value || "").toLowerCase().includes(needle))) continue;
    if (!groups.has(stamp)) groups.set(stamp, []);
    groups.get(stamp).push(project);
  }
  const matches = [...groups.values()].flat();

  const dots = projects.map(p => {
    let cls = "rail-dot";
    if (p.id === act) cls += " active";
    if (p.status === "done") cls += " done";
    else if (p.status === "error" || p.status === "qc_failed") cls += " err";
    const secs = Number(Number(p.total_seconds || 0).toFixed(1));
    const title = `${p.title} ${stLabel(p.status)} ${secs} 秒`.trim();
    return (
      <div key={p.id} className={cls} title={title}
           role="button" tabIndex={0} aria-label={"打开项目 " + title}
           onClick={() => loadProjectIfNeeded(p.id)}
           onKeyDown={e => {
             if (e.key === "Enter" || e.key === " ") { e.preventDefault(); loadProjectIfNeeded(p.id); }
           }} />
    );
  });

  return (
    <>
      <aside id="projectPane" aria-label="项目列表">
        <div className="pane-title">
          <span>项目</span>
          {access.can_write && <button className="mini-btn" onClick={openTrash} aria-label="打开回收站">回收站</button>}
        </div>
        <label className="upload" id="uploadBox" style={importing ? { opacity: 0.5 } : undefined}>
          <input type="file" id="fileInput" className="sr-only" accept=".md,.txt,.docx"
                 aria-label={importLabel} disabled={!access.can_write || importing} onChange={onFilePicked} />
          {importing
            ? <div>正在提交…</div>
            : <div>＋ {importLabel}<br/><small>支持 .md / .txt / .docx</small></div>}
        </label>
        {automaticImport && importTasks.filter(task => !task.project_id).map(task =>
          <ImportTask key={task.id} task={task} compact />)}
        <input className="project-search" type="search" aria-label="搜索分镜表" placeholder="搜索剧名、日期或项目 ID"
          value={query} onChange={e => setQuery(e.target.value)}
          onKeyDown={e => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === "Escape") setQuery("");
            if (e.key === "Enter" && matches.length === 1) loadProjectIfNeeded(matches[0].id);
          }} />
        {needle && <small className="dim" role="status">{matches.length ? `找到 ${matches.length} 个项目` : "没有匹配的项目"}</small>}
        <div id="projectList" className="project-groups">
          {[...groups].map(([day, items], index) => {
            const open = Boolean(needle) || (expanded[day] ?? (index === 0 || items.some(p => p.id === act)));
            return <section key={day}>
              <button type="button" className="project-day" aria-expanded={open} disabled={Boolean(needle)}
                onClick={() => setExpanded(prev => ({ ...prev, [day]: !open }))}>
                <span aria-hidden="true">{open ? "▾" : "▸"}</span> {day}<span className="project-count">{items.length}</span>
              </button>
              {open && <ul className="project-list" role="list">
          {items.map(p => {
            const shotsTxt = p.id === current?.id && segData?.groups
              ? ` · ${segData.groups.length} 镜`
              : ((p.total_shots || p.total_groups) ? ` · ${p.total_shots || p.total_groups} 镜` : "");
            return (
              <li key={p.id} data-id={p.id} className={act === p.id ? "active" : ""}
                  tabIndex={0} onKeyDown={e => {
                    if (e.target === e.currentTarget && ["Enter", " "].includes(e.key)) {
                      e.preventDefault();
                      loadProjectIfNeeded(p.id);
                    }
                  }} onClick={() => loadProjectIfNeeded(p.id)}>
                <button className="pdel" title="移入回收站" aria-label={"删除项目 " + p.title}
                        onClick={e => { e.stopPropagation(); askDelete(p.id, p.title); }}>×</button>
                <span className={"st " + (p.status || "idle")}>{stLabel(p.status)}</span>
                {p.title}
                <small>{Number(Number(p.total_seconds || 0).toFixed(1))} 秒
                  <span className="project-shots">{shotsTxt}</span></small>
              </li>
            );
          })}
              </ul>}
            </section>;
          })}
        </div>
      </aside>

      {/* 折叠后的图标条 */}
      <nav id="paneRail" className="pane-rail" aria-label="折叠的项目栏">
        <button className="rail-btn" onClick={() => setPaneCollapsed(false)} aria-label="展开项目栏" title="展开">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M9 6l6 6-6 6" stroke="currentColor" strokeWidth="1.8"
                  strokeLinecap="round" strokeLinejoin="round"/>
          </svg>
        </button>
        <label className="rail-btn" htmlFor="fileInput" title={importLabel}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="1.8"
                  strokeLinecap="round"/>
          </svg>
        </label>
        {access.can_write && <button className="rail-btn" onClick={openTrash} title="回收站" aria-label="回收站">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13" stroke="currentColor"
                  strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/>
          </svg>
        </button>}
        <div className="rail-sep"></div>
        <div id="railDots" className="rail-dots">{dots}</div>
      </nav>
    </>
  );
}
