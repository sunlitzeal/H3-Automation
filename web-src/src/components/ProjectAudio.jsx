import { useEffect, useRef, useState } from "react";
import { useApp } from "../App";
import { useUI } from "../ui";
import "../styles/project-audio.css";

export const audioModes = {
  source: "参考并保留原声",
  reference: "仅作生成参考",
  export: "仅在合成时配音",
};

const help = {
  source: "分段送入 H3，片段请求使用原声。合成时从导入音频重新取声，替换片段音轨。",
  reference: "分段送入 H3 作为声音和节奏参考。片段及合成保留模型生成的声音。",
  export: "生成过程不受影响。合成时使用导入音频替换片段音轨，适合已有视频。",
};

export function ProjectAudio() {
  const { current, saveAudio, updatingStoryboard } = useApp();
  const { toast } = useUI();
  const track = current.audio;
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [choice, setChoice] = useState("source");
  const [playing, setPlaying] = useState("");
  const fileInput = useRef(null);
  const player = useRef(null);
  const limit = useRef(null);
  const mode = track?.mode || choice;
  const locked = busy || current.running || updatingStoryboard;
  const url = "/api/projects/" + encodeURIComponent(current.id) + "/audio";
  const groups = current.storyboard.groups || current.storyboard.blocks || [];
  const delta = track ? track.duration - track.frames / 24 : 0;
  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => {
      if (limit.current != null && player.current?.currentTime >= limit.current) stop();
    }, 15);
    return () => window.clearInterval(timer);
  }, [playing]);
  function stop() {
    limit.current = null;
    setPlaying("");
    player.current?.pause();
  }
  async function change(method, value, file) {
    stop();
    setMessage("");
    setBusy(true);
    try {
      await saveAudio(current.id, method, value, file);
      setChoice(value || "source");
      toast(method === "DELETE" ? "已解除音频绑定" : "项目音频已保存");
    } catch (error) {
      setMessage(error.message);
    } finally { setBusy(false); }
  }
  async function listen(id, range) {
    if (playing === id) return stop();
    const audio = player.current;
    setMessage("");
    audio.currentTime = range.start / 24;
    limit.current = range.end / 24;
    setPlaying(id);
    try { await audio.play(); }
    catch { stop(); setMessage("无法试听，请检查音频文件。"); }
  }
  return <div className="project-audio">
    <section>
      <h3>项目音频</h3>
      <p className="dim sm">MP3、WAV、FLAC · 最大 128 MB · 最长 30 分钟</p>
      <div className="audio-controls">
        <input ref={fileInput} type="file" hidden accept=".mp3,.wav,.flac"
          onChange={e => {
            const file = e.target.files[0];
            e.target.value = "";
            if (!file) return;
            if (file.size > 128 * 1024 * 1024) return setMessage("文件超过 128 MB");
            change("POST", mode, file);
          }}/>
        <button type="button" className="primary" disabled={locked} onClick={() => fileInput.current.click()}>
          {busy ? "正在保存…" : track ? "替换音频" : "选择音频文件"}</button>
        {track && <button type="button" disabled={locked} onClick={() => change("DELETE")}>解除绑定</button>}
        {current.running && <span className="dim sm">本轮结束后可修改</span>}
      </div>
      {message && <p role="alert" className="err">{message}</p>}
      {track && <>
        <div className="audio-file"><strong>{track.name}</strong><span>{track.duration.toFixed(3)} 秒</span></div>
        {track.error && <p role="alert" className="err">{track.error}</p>}
        <audio aria-label="试听项目音频" key={track.key} controls preload="metadata" ref={player}
          src={url + "?v=" + track.key} onPause={stop}/>
      </>}
      <label className="audio-controls">音频用途
        <select value={mode} disabled={locked} onChange={e => track ? change("PATCH", e.target.value) : setChoice(e.target.value)}>
          {Object.entries(audioModes).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <p>{help[mode]}</p>
      <p className="dim sm">修改只影响后续生成或合成，已有片段不会自动重跑。参考音频不能保证逐字对口型。</p>
    </section>
    <section>
      <h3>分组试听</h3>
      {!track || track.error ? <p className="dim">导入后按剪辑表中的「成片帧区间」自动分段。没有剪辑表时，按分组生成时长顺排。</p> : <>
        <p className="dim sm">{track.cut_list ? "按成片帧区间" : "按生成时长"} · {Object.keys(track.ranges).length} 组 · {(track.frames / 24).toFixed(3)} 秒</p>
        {Math.abs(delta) > 1 / 24 && <p className="warn">音频比时间线{delta < 0 ? "短" : "长"} {Math.abs(delta).toFixed(2)} 秒，{delta < 0 ? "不足部分在原声合成时补静音" : "超出部分不使用"}。</p>}
        <div className="audio-cues">
          {Object.entries(track.ranges).map(([id, r]) => {
            const title = groups.find(g => g.id === id)?.title;
            return <div key={id}>
              <span title={title}>{id} {title}</span>
              <small>{(r.start / 24).toFixed(3)} – {(r.end / 24).toFixed(3)} 秒</small>
              <button className="mini-btn" type="button" aria-label={id + (playing === id ? "暂停" : "试听")}
                disabled={r.start / 24 >= track.duration} onClick={() => listen(id, r)}>
                {r.start / 24 >= track.duration ? "无音频" : playing === id ? "暂停" : "试听"}
              </button>
            </div>;
          })}
        </div>
      </>}
    </section>
  </div>;
}
