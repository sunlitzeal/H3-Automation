/* 合成导出页（原 renderExport + playHist + stitchNow） */
import { useEffect, useRef, useState } from "react";
import { useApp } from "../App";
import { fmtSize } from "../api";

export function ExportPanel() {
  const { current, segData, selected, stitchHist, stitchNow, openFinalFull, access } = useApp();
  const [histIdx, setHistIdx] = useState(0);
  const [result, setResult] = useState(null);
  const videoRef = useRef(null);

  // 合成历史更新后回到最新一条
  useEffect(() => setHistIdx(0), [stitchHist]);

  const all = (segData && segData.groups) || [];
  const ready = all.filter(g => g.status === "done" || g.status === "qc_failed");
  const target = selected.size ? ready.filter(g => selected.has(g.id)) : ready;
  const original = current.audio && current.audio.mode !== "reference";
  const seconds = g => {
    const r = original && current.audio.ranges[g.id];
    return r ? (r.end - r.start) / 24 : (g.seconds || 0);
  };
  const totalSec = target.reduce((a, g) => a + seconds(g), 0);
  const first = stitchHist[0];
  const cur = stitchHist[Math.min(histIdx, Math.max(0, stitchHist.length - 1))];

  const finalUrl = h =>
    `/api/final_video?pid=${encodeURIComponent(current.id)}&filename=${encodeURIComponent(h.filename)}`;

  const doStitch = () => {
    setResult({ busy: true, msg: "合成中…（片段较多时需要几分钟）" });
    stitchNow(res => setResult(res));
  };

  const playHist = i => {
    const h = stitchHist[i];
    if (!h) return;
    setHistIdx(i);
    if (videoRef.current) {
      videoRef.current.src = finalUrl(h);
      videoRef.current.play().catch(() => {});
    }
  };

  return (
    <div className="export-layout">
      <div className="export-main">
        <h3>合成成片</h3>
        {original && <p className="dim sm">按所选分组取原声 · {current.audio.name}</p>}
        <p className="dim sm">{access.can_write ? "将按镜头顺序拼接" : "可用于合成的片段共"}
          <b>{target.length}</b> 个，预计 <b>{totalSec.toFixed(1)}</b> 秒。</p>
        <div className="export-list">
          {target.length ? target.map((g, i) => (
            <div className="exp-row" key={g.id}>
              <span className="exp-idx">{i + 1}</span>
              <span className="exp-id">{g.id}</span>
              <span className="exp-title">{g.desc || g.title || ""}</span>
              <span className="exp-sec">{seconds(g).toFixed(3)}s</span>
              <span className={g.qc?.ok ? "ok" : g.qc?.ok === false ? "err" : "dim"}>
                {g.qc?.ok ? "✓" : g.qc?.ok === false ? "✗" : "—"}</span>
            </div>
          )) : <p className="dim">没有可合成的片段</p>}
        </div>
        {access.can_write && <button className="primary lg" onClick={doStitch} disabled={!target.length}>
          🎬 合成成片（{target.length}）</button>}
        <div id="stitchResult" className="stitch-result">
          {result ? <span className={result.ok === false ? "err" : ""}>{result.msg}</span> : null}
        </div>
      </div>

      <div className="export-side">
        <div className="player-box">
          <div className="player-head">
            <span>成品预览</span>
            {first ? <span className="dim sm">{first.time_str || ""}</span> : null}
          </div>
          {cur ? (
            <>
              <video className="final-player" controls preload="metadata" ref={videoRef}
                     src={finalUrl(cur)}></video>
              <div className="player-meta">
                <span>{cur.filename}</span>
                <span className="dim sm">{fmtSize(cur.size)} · {cur.count} 片段</span>
              </div>
              <div className="player-acts">
                <a className="sbtn" href={finalUrl(cur)} download={cur.filename}>下载</a>
                <button className="sbtn" onClick={() => openFinalFull(cur.filename)}>全屏</button>
              </div>
            </>
          ) : (
            <div className="player-empty">
              <div className="pe-icon">🎬</div>
              <p className="dim sm">还没有合成过成片</p>
              {access.can_write && <p className="dim sm">点击「合成成片」后在这里预览</p>}
            </div>
          )}
        </div>

        {stitchHist.length > 1 ? (
          <div className="hist-box">
            <div className="hist-head">合成历史（{stitchHist.length}）</div>
            <div className="hist-list">
              {stitchHist.map((h, i) => (
                <div key={i} className={"hist-row" + (i === histIdx ? " cur" : "")}
                     onClick={() => playHist(i)} role="button" tabIndex={0}
                     onKeyDown={e => {
                       if (e.key === "Enter" || e.key === " ") { e.preventDefault(); playHist(i); }
                     }}>
                  <span className="hist-idx">{i + 1}</span>
                  <span className="hist-name">{h.filename}</span>
                  <span className="hist-meta">{h.count}片段 · {fmtSize(h.size)}</span>
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
