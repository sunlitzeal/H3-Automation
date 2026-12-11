/* 生成进度页（原 renderGen + refreshRunBar + refreshRunLog） */
import { useEffect, useRef, useState } from "react";
import { useApp } from "../App";
import { aspectOptions } from "../api";
import { AspectChoices } from "./Dialogs";

export function GenPanel() {
  const { current, segData, selected, runProject, stopProject, access, tab } = useApp();

  const st = current.state || {};
  const settings = Object.assign({ seed: 666, aspect_ratio: "" }, st.settings || {});
  const [seed, setSeed] = useState(settings.seed);
  const [aspect, setAspect] = useState(settings.aspect_ratio);
  const [force, setForce] = useState(false);

  // 项目切换时重置表单（原 renderGen 重建 HTML 的等价行为）
  useEffect(() => {
    setSeed(settings.seed);
    setAspect(settings.aspect_ratio);
    setForce(false);
  }, [current.id]);

  const all = (segData && segData.groups) || [];
  const hasSel = selected.size > 0;
  const pool = hasSel ? all.filter(g => selected.has(g.id)) : all;
  const scopeVideos = new Set(pool.map(g => g.video_no)).size;
  const poolSec = pool.reduce((a, g) => a + (g.seconds || 0), 0);
  const done = pool.filter(g => g.status === "done").length;
  const pending = pool.filter(g => g.status !== "done").length;
  const failed = pool.filter(g => ["qc_failed", "error", "timeout"].includes(g.status)).length;
  const count = hasSel ? pool.length : pending;
  const activeShots = all.filter(g => ["sampling", "running"].includes(g.status)).map(g => g.id);
  const { total, cumulative, active } = generationTiming(st.log || [], current.running);
  const elapsed = total === null ? "—" : formatElapsed(total);

  const ratios = aspectOptions(access.aspect_presets);
  const submit = () => runProject({ force, seed: +seed, ...(ratios.length && { aspect_ratio: aspect }) });

  return (
    <>
      <div className="generation-overview">
        <div className="runtarget-bar">
          <span className="runtarget">
            {current.running ? (current.stop_requested ? "将在当前镜头完成并保存后停止"
                    : activeShots.length ? `正在生成 · ${activeShots.join("、")}` : "项目正在运行")
                    : !access.can_write ? (hasSel ? `正在查看已勾选的 ${pool.length} 个镜头` : "正在查看整个项目")
                    : hasSel ? `将生成：已选中的 ${pool.length} 个镜头`
                    : `将生成：所有待跑镜头（${pending} 个）`}
          </span>
        </div>
        <div className="gen-stats">
          <div className={"stat" + (hasSel ? " sel" : "")}>
            <b>{pool.length}</b><span>{hasSel ? "选中镜头" : "总镜头"}</span></div>
          <div className="stat"><b>{scopeVideos}</b><span>涉及视频</span></div>
          <div className="stat ok"><b>{poolSec.toFixed(1)} 秒</b><span>视频时长</span></div>
          <div className="stat good" title="按项目的运行日志累计，包含本轮已用时间。">
            <b style={{ fontSize: "var(--fs-md)" }}>{cumulative === null ? "—" : formatElapsed(cumulative)}</b>
            <span>生成总耗时</span>
          </div>
          <div className="stat good"
               title="从本轮开始生成计时，包含本轮排队、质检和自动重试。">
            <b style={{ fontSize: "var(--fs-md)" }}>{elapsed}</b>
            <span>本轮生成耗时{active ? " · 计时中" : ""}</span>
          </div>
          <div className="stat good"><b>{done}</b><span>已完成</span></div>
          <div className="stat"><b>{pending}</b><span>待生成</span></div>
          <div className={"stat" + (failed ? " err" : "")}><b>{failed}</b><span>失败</span></div>
          <div className="stat"><b>{current.running ? "运行中" : "空闲"}</b><span>状态</span></div>
        </div>
        <div className="run-meter">
          <label htmlFor="runProgress" id="runProgressLabel">{done} / {pool.length} 镜已完成</label>
          <progress id="runProgress" max={Math.max(1, pool.length)} value={done}></progress>
        </div>
      </div>
      <div className="generation-workspace">
        <section className="runbar" aria-labelledby="run-settings">
          <h2 id="run-settings">生成设置</h2>
          <label className="run-field">随机种子（Seed）
            <input type="number" value={seed} min="0" step="1" onChange={e => setSeed(e.target.value)}
                   className="num" aria-describedby="seed-help" />
            <small id="seed-help" className="dim">固定种子方便复现。换一个数可以尝试不同结果。</small>
          </label>
          <label className="run-field">画幅比例
            <select id="generationAspect" value={aspect} disabled={!ratios.length}
                    onChange={e => setAspect(e.target.value)}>
              <AspectChoices options={ratios} />
            </select>
            {!ratios.length && <small className="dim">平台更新启动后可选画幅</small>}
          </label>
          <label><input type="checkbox" checked={force}
                        onChange={e => setForce(e.target.checked)} /> 强制重跑</label>
          <div className="run-actions">
            <button className="primary" onClick={submit}
                    disabled={current.running || count === 0}>
              ▶ 开始生成（{count} 镜）</button>
            <button id="stopRunBtn" className="danger" onClick={stopProject}
                    disabled={!access.graceful_stop || !current.running || current.stop_requested}
                    title={!access.graceful_stop ? "平台更新启动后可用" : undefined}>
              {current.stop_requested ? "等待当前镜头" : "本镜结束后停止"}
            </button>
          </div>
        </section>
        <RunLog key={current.id} entries={st.log || []} visible={tab === "gen"} />
      </div>
    </>
  );
}

function clockSeconds(stamp) {
  const [hours, minutes, seconds] = stamp.split(":").map(Number);
  return hours * 3600 + minutes * 60 + seconds;
}

function generationTiming(entries, running, now = new Date()) {
  let dayOffset = 0;
  let lastTime = 0;
  let start = null;
  let total = null;
  let cumulative = null;
  let dryRun = false;
  for (const line of entries) {
    const record = line.match(/^\[(\d{2}:\d{2}:\d{2})\] (.*)/);
    if (!record) continue;
    const [, stamp, message] = record;
    const time = clockSeconds(stamp);
    if (time < lastTime) dayOffset += 86400;
    lastTime = time;
    if (/^开始：\d+ 个视频块/.test(message)) {
      dryRun = message.includes("试运行");
      if (!dryRun) {
        start = dayOffset + time;
        total = null;
      }
    } else if (/^(流水线结束：|流水线异常:|初始化失败:)/.test(message)) {
      if (start !== null) {
        total = dayOffset + time - start;
        cumulative = (cumulative ?? 0) + total;
      }
      start = null;
      dryRun = false;
    }
  }
  if (running && !dryRun) {
    if (start === null) return { total: 0, cumulative: cumulative ?? 0, active: true };
    const stamp = now.toLocaleTimeString("en-GB", { timeZone: "Asia/Shanghai", hour12: false });
    const time = clockSeconds(stamp);
    const currentElapsed = dayOffset + time + (time < lastTime ? 86400 : 0) - start;
    return { total: currentElapsed, cumulative: (cumulative ?? 0) + currentElapsed, active: true };
  }
  return { total, cumulative, active: false };
}

function formatElapsed(seconds) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  const remainder = seconds % 60;
  return [hours && `${hours}时`, (hours || minutes) && `${minutes}分`, `${remainder}秒`].filter(Boolean).join(" ");
}

function RunLog({ entries, visible }) {
  const [query, setQuery] = useState("");
  const [following, setFollowing] = useState(true);
  const boxRef = useRef(null);
  const lastTop = useRef(0);
  const term = query.trim().normalize("NFKC").toLowerCase();
  const matches = term ? entries.filter(line => line.normalize("NFKC").toLowerCase().includes(term)) : entries;
  const logText = matches.join("\n");
  useEffect(() => {
    const box = boxRef.current;
    if (visible && following && box) {
      box.scrollTop = box.scrollHeight;
      lastTop.current = box.scrollTop;
    }
  }, [logText, visible, following]);

  return (
    <section className="run-console" aria-labelledby="run-log-title">
      <div className="run-log-toolbar">
        <div className="log-heading">
          <h2 id="run-log-title">运行日志</h2>
          <small id="logMatchCount">{term ? `匹配 ${matches.length} / ${entries.length} 条` : `最近 ${entries.length} 条`}</small>
        </div>
        <div className="log-controls">
          <label><span className="sr-only">搜索运行日志</span>
            <input id="logSearch" type="search" placeholder="搜索日志或镜号…" value={query}
                   onChange={e => setQuery(e.target.value)} /></label>
          <button type="button" id="logFollow" aria-pressed={following}
                  onClick={() => setFollowing(value => !value)}>跟随最新</button>
        </div>
      </div>
      <div className="logbox" id="runLog" tabIndex={0} ref={boxRef}
           onScroll={e => {
             const box = e.currentTarget;
             if (box.scrollTop < lastTop.current && box.scrollHeight - box.clientHeight - box.scrollTop > 24) {
               setFollowing(false);
             }
             lastTop.current = box.scrollTop;
           }}
           aria-labelledby="run-log-title">{logText || (term ? "没有匹配的日志" : "启动生成后，运行日志会显示在这里。")}</div>
    </section>
  );
}
