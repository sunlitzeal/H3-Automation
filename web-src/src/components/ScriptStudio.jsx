import { useEffect, useRef, useState } from "react";
import { assetRequest } from "../api";
import referencePhoto from "../media/studio-reference.webp";
import "../styles/script-studio.css";

const BASE = "/api/script-generation";
const LABELS = {
  queued: "排队中", planning: "分析剧本", generating: "生成中", done: "素材齐全",
  partial: "部分完成", error: "待处理", interrupted: "等待继续", waiting: "待生成",
  ready: "已出图", photo: "待上传实拍",
};
const KINDS = { character: "人物", location: "场景", prop: "道具" };
const SOURCES = { flow: "Google Flow", codex: "Codex", gemini: "Gemini", openai: "OpenAI", upload: "本地上传",
  library: "素材库", local: "本机 ComfyUI", mj: "本机 MJ" };
const PLANNERS = [["agy", "Antigravity"], ["codex", "Codex CLI"], ["gemini", "Gemini API"]];
const PROVIDERS = [
  ["flow", "Google Flow · 0 积分"], ["codex", "Codex 内置生图"],
  ["gemini", "Gemini API"], ["openai", "OpenAI Images API"],
  ["mj", "本机 MJ · sunlitzeal"],
];
const ACTIVE = new Set(["queued", "planning", "generating"]);
const json = (method, body) => ({ method, body: JSON.stringify(body), headers: { "Content-Type": "application/json" } });

function Status({ state, children }) {
  return <span className="studio-status" data-state={state}>{children || LABELS[state]}</span>;
}

function SelectService({ value, set, entries, availability }) {
  return <select value={value} onChange={event => set(event.target.value)}>
    {entries.map(([id, label]) => <option key={id} value={id} disabled={availability?.[id] === false}>
      {label}{availability?.[id] === false ? " · 待配置" : ""}
    </option>)}
  </select>;
}

function Settings({ services, planner, setPlanner, provider, setProvider, ratio, setRatio }) {
  return <div className="studio-settings">
    <label>剧本分析<SelectService value={planner} set={setPlanner} entries={PLANNERS}
      availability={services?.planning} /></label>
    <label>素材生图<SelectService value={provider} set={setProvider} entries={PROVIDERS}
      availability={services?.images} /></label>
    {setRatio && <label>成片比例<select value={ratio} onChange={event => setRatio(event.target.value)}>
      <option>16:9</option><option>9:16</option><option>1:1</option>
    </select></label>}
  </div>;
}

function UploadArea({ file, acceptFile, disabled }) {
  const input = useRef(null);
  const [dragging, setDragging] = useState(false);
  return <div className="studio-drop" data-dragging={dragging} data-file={!!file}
    onDragOver={event => {
      event.preventDefault();
      if (!disabled && event.dataTransfer.types.includes("Files")) setDragging(true);
    }}
    onDragLeave={event => {
      if (!event.currentTarget.contains(event.relatedTarget)) setDragging(false);
    }}
    onDrop={event => {
      event.preventDefault();
      setDragging(false);
      if (!disabled) acceptFile(event.dataTransfer.files[0]);
    }}>
    <input ref={input} type="file" className="studio-sr-only" tabIndex={-1} aria-label="剧本文件"
      accept=".md,.txt,.docx" disabled={disabled} onChange={event => {
        acceptFile(event.target.files[0]);
        event.target.value = "";
      }} />
    <span className={file ? "studio-paper-icon" : "studio-upload-icon"} aria-hidden="true" />
    <div className="studio-drop-copy">
      <strong>{file ? file.name : "将剧本拖到这里"}</strong>
      <span>{file ? `${(file.size / 1024).toFixed(file.size < 1024 * 1024 ? 0 : 1)} KB` :
        "支持 Word、Markdown、TXT，最大 8 MB"}</span>
    </div>
    <button type="button" className="studio-button studio-file-button" disabled={disabled}
      onClick={() => input.current.click()}>{file ? "更换文件" : "选择剧本"}</button>
  </div>;
}

function ReferencePreview() {
  return <figure className="studio-sample">
    <div className="studio-sample-frame">
      <img src={referencePhoto} alt="示例画面，河岸监测站、工作人员与设备箱" width="1536" height="1024" />
      <figcaption><span>素材示例</span><strong>河岸监测站</strong></figcaption>
    </div>
    <div className="studio-sample-types">
      <div><strong>人物</strong><span>外观与服装</span></div>
      <div><strong>场景</strong><span>地点与光线</span></div>
      <div><strong>道具</strong><span>物件与设备</span></div>
    </div>
  </figure>;
}

function Preview({ url, name, onClose }) {
  const dialog = useRef(null);
  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, []);
  return <dialog ref={dialog} className="studio-preview" aria-label={name} onCancel={onClose}
    onClick={event => { if (event.target === dialog.current) onClose(); }}>
    <div><strong>{name}</strong><button type="button" className="studio-button" autoFocus onClick={onClose}>关闭</button></div>
    <img src={url} alt={name} />
  </dialog>;
}

function TaskList({ jobs, selected, choose }) {
  return <section className="studio-task-list" aria-label="出图任务">
    <h2>出图任务 <span>{jobs.length}</span></h2>
    {jobs.map(job => <button type="button" key={job.id} aria-pressed={selected === job.id}
      className="studio-task" onClick={() => choose(job.id)}>
      <strong>{job.title}</strong>
      <span><Status state={job.status} />{job.assets.length > 0 && <small>{job.assets.length} 张</small>}</span>
    </button>)}
  </section>;
}

function AssetCard({ asset, imageUrl, show, busy, active, available, onAdopt, onUpload, onRerun }) {
  const [prompt, setPrompt] = useState(null);
  const last = asset.versions.at(-1);
  const candidate = last && last.id !== asset.active;
  const controlsLocked = busy || active;

  function preview(version, label) {
    show({ url: imageUrl(version), name: label });
  }

  return <article className="studio-asset">
    {last ? <button type="button" className="studio-asset-image"
      aria-label={`查看原图：${asset.name}`} onClick={() => preview(last.id, asset.name)}>
      <img src={imageUrl(last.id)} alt="" loading="lazy" />
      <span className="studio-image-tag">{candidate ? "待采用" : "已挂图"}</span>
      <span className="studio-image-open">查看原图 ↗</span>
    </button> : <div className="studio-asset-image studio-asset-placeholder">
      <span className="studio-frame-icon" aria-hidden="true" /><Status state={asset.state} />
    </div>}

    <div className="studio-asset-body">
      <div className="studio-asset-kicker">{KINDS[asset.kind]}{last ? " / " + SOURCES[last.provider] : ""}</div>
      <h3>{asset.name}</h3>
      {asset.illustrative_active && <p className="studio-note">当前挂图为设备示意，可替换为实拍图。</p>}
      {asset.error && <p className="studio-asset-error">{asset.error}</p>}

      <div className="studio-asset-actions">
        {candidate && <button type="button" className="studio-button studio-adopt" disabled={controlsLocked}
          onClick={() => onAdopt(last.id)}>采用这张</button>}
        {!asset.requires_photo && <button type="button" className="studio-button"
          disabled={controlsLocked || !available} onClick={() => setPrompt(prompt === null ? asset.prompt : null)}>
          {prompt === null ? "单张重跑" : "收起提示词"}
        </button>}
        <label className="studio-button studio-photo-button" data-disabled={controlsLocked}>
          {asset.requires_photo ? "上传实拍图" : "上传本地图片"}
          <input className="studio-sr-only" type="file" accept="image/*" disabled={controlsLocked} onChange={event => {
            const photo = event.target.files[0];
            event.target.value = "";
            if (photo) onUpload(photo);
          }} />
        </label>
      </div>

      {prompt !== null && <form className="studio-edit" onSubmit={async event => {
        event.preventDefault();
        if (await onRerun(prompt)) setPrompt(null);
      }}>
        <label>图片提示词<textarea value={prompt} minLength={12} maxLength={1800} required
          onChange={event => setPrompt(event.target.value)} /></label>
        <button className="studio-button studio-primary" disabled={controlsLocked || !available}>提交重跑</button>
      </form>}

      {asset.versions.length > 1 && <details className="studio-versions">
        <summary>查看版本 <span>{asset.versions.length}</span></summary>
        {asset.versions.map((version, index) => <div key={version.id} className="studio-version">
          <button type="button" className="studio-button" onClick={() => preview(version.id, `${asset.name} · 版本 ${index + 1}`)}>
            版本 {index + 1}
          </button>
          {asset.active === version.id ? <span>已挂图</span> : <button type="button" className="studio-button"
            disabled={controlsLocked} onClick={() => onAdopt(version.id)}>采用</button>}
        </div>)}
      </details>}
    </div>
  </article>;
}

export function ScriptStudio() {
  const [services, setServices] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [selected, setSelected] = useState(() => new URLSearchParams(location.search).get("job"));
  const [creating, setCreating] = useState(false);
  const [planner, setPlanner] = useState("agy");
  const [provider, setProvider] = useState("flow");
  const [ratio, setRatio] = useState("16:9");
  const [file, setFile] = useState(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("all");
  const [preview, setPreview] = useState(null);
  const change = useRef(0);
  const job = creating ? null : jobs.find(item => item.id === selected);
  const settings = { services, planner, setPlanner, provider, setProvider };

  useEffect(() => {
    let cancelled = false;
    let inFlight = false;
    async function refresh() {
      if (inFlight) return;
      inFlight = true;
      const revision = change.current;
      try {
        const [all, available] = await Promise.all([assetRequest(BASE + "/jobs"), assetRequest(BASE + "/options")]);
        if (!cancelled && revision === change.current) {
          setJobs(all);
          setServices(available);
          setSelected(id => all.some(item => item.id === id) ? id : all[0]?.id ?? null);
        }
      } catch (error) {
        if (!cancelled && revision === change.current) setMessage(error.message);
      } finally {
        inFlight = false;
      }
    }
    refresh();
    const timer = setInterval(refresh, 3500);
    return () => { cancelled = true; clearInterval(timer); };
  }, []);

  function choose(id) {
    setSelected(id);
    setCreating(false);
    setFilter("all");
    setMessage("");
    history.replaceState(null, "", "/?mode=script&job=" + encodeURIComponent(id));
  }

  function startNew() {
    setCreating(true);
    setMessage("");
    history.replaceState(null, "", "/?mode=script");
  }

  async function action(callback) {
    change.current += 1;
    setBusy(true);
    setMessage("");
    try {
      const updated = await callback();
      setJobs(all => [updated, ...all.filter(item => item.id !== updated.id)]
        .sort((a, b) => b.created - a.created));
      if (creating || selected !== updated.id) choose(updated.id);
      return true;
    } catch (error) {
      setMessage(error.message);
      return false;
    } finally {
      change.current += 1;
      setBusy(false);
    }
  }

  function acceptFile(candidate) {
    if (!candidate) return;
    if (!/\.(docx|md|txt)$/i.test(candidate.name) || !candidate.size || candidate.size > 8 * 1024 * 1024) {
      setMessage("请选择不超过 8 MB 的 Word、Markdown 或 TXT 文件。");
      return;
    }
    setFile(candidate);
    setMessage("");
  }

  async function create(event) {
    event.preventDefault();
    if (!file || busy || !services?.images?.[provider]) return;
    const params = new URLSearchParams({ filename: file.name, planner, provider, ratio });
    if (await action(() => assetRequest(BASE + "/jobs?" + params, { method: "POST", body: file }))) setFile(null);
  }

  const taskUrl = job && `${BASE}/jobs/${job.id}`;
  const rerun = body => action(() => assetRequest(taskUrl + "/rerun", json("POST", { planner, provider, ...body })));
  const active = ACTIVE.has(job?.status);
  const available = services?.images?.[provider];
  const mounted = job?.assets.filter(asset => asset.active).length ?? 0;
  const total = job?.assets.length ?? 0;
  const canContinue = job && ["partial", "error", "interrupted"].includes(job.status) &&
    (!job.project_id || job.assets.some(asset => asset.state !== "ready" && !asset.requires_photo));

  return <div className="script-studio">
    <div className="studio-topbar">
      <div className="studio-topbar-inner">
        <div className="studio-brand"><span className="studio-mark" aria-hidden="true" />
          <span>剧本流水线</span><span className="studio-brand-divider" /><span className="studio-brand-page">自动出图</span>
        </div>
        <nav aria-label="工作台切换">
          <a className="studio-button" href="/?mode=classic">← 旧版导演台</a>
          {job && <button type="button" className="studio-button studio-primary" disabled={busy}
            onClick={startNew}>＋ 新建任务</button>}
        </nav>
      </div>
    </div>

    <main className="studio-content">
      {message && <div className="studio-alert" role="alert">{message}</div>}
      {!job ? <>
        <div className="studio-intro">
          <h1>剧本自动出图</h1>
          <p>导入剧本，生成分镜和可复用的人物、场景、道具参考图。</p>
        </div>
        <div className="studio-onboarding">
          <form className="studio-import" onSubmit={create}>
            <div><h2>导入剧本</h2><p>生成后的素材会自动挂到对应分镜。</p></div>
            <UploadArea file={file} acceptFile={acceptFile} disabled={busy} />
            <div className="studio-config">
              <Settings {...settings} ratio={ratio} setRatio={setRatio} />
              <p className="studio-note">{provider === "flow" ? "Google Flow 使用专用 Chrome 的登录状态。" :
                provider === "codex" ? "生图使用本机已登录的 Codex 额度。" :
                provider === "mj" ? "MJ 使用 sunlitzeal 本机引擎（Krea2 + MJ 风格 LoRA），未启动时自动拉起，等视频任务空闲后出图。" :
                "生图使用已配置的 API 额度。"}
                {" "}剧本会发送到所选分析服务。</p>
            </div>
            <button className="studio-button studio-primary studio-submit" disabled={!file || busy || !available}>
              {busy ? "正在导入…" : "导入并自动出图"}<span aria-hidden="true">→</span>
            </button>
          </form>
          <ReferencePreview />
        </div>
        {jobs.length > 0 && <div className="studio-recent"><TaskList jobs={jobs} choose={choose} /></div>}
      </> : <div className="studio-workbench">
        <TaskList jobs={jobs} selected={job.id} choose={choose} />
        <section className="studio-gallery" aria-label="素材墙">
          <div className="studio-gallery-head">
            <div><Status state={job.status} /><h1>{job.title}</h1></div>
            <div className="studio-gallery-actions">
              {canContinue && <button type="button" className="studio-button" disabled={busy || !available}
                onClick={() => rerun({})}>继续未完成素材</button>}
              {job.project_id && <a className="studio-button studio-primary"
                href={`/?project=${encodeURIComponent(job.project_id)}`}>打开分镜墙 <span aria-hidden="true">↗</span></a>}
            </div>
          </div>
          {total > 0 && <div className="studio-progress" role="status">
            <span>已挂图 <strong>{mounted} / {total}</strong></span>
            <progress aria-label="素材挂图进度" value={mounted} max={total} />
          </div>}
          {job.error && <div className="studio-alert" role="alert">{job.error}</div>}
          <details className="studio-provider-panel">
            <summary>生成设置 <span>{SOURCES[provider]} · 用于继续生成和重跑</span></summary>
            <Settings {...settings} />
          </details>

          {total ? <>
            <div className="studio-board-head">
              <h2>素材墙</h2>
              <div className="studio-filters" role="group" aria-label="筛选素材类型">
                {[["all", "全部"], ...Object.entries(KINDS)].map(([key, label]) => {
                  const count = key === "all" ? total : job.assets.filter(asset => asset.kind === key).length;
                  return <button type="button" key={key} aria-pressed={filter === key} disabled={!count}
                    onClick={() => setFilter(key)}>{label} <span>{count}</span></button>;
                })}
              </div>
            </div>
            <div className="studio-cards">{job.assets.filter(asset => filter === "all" || filter === asset.kind)
              .map(asset => {
                const route = taskUrl + "/assets/" + encodeURIComponent(asset.id);
                return <AssetCard key={job.id + "/" + asset.id} asset={asset} busy={busy} active={active}
                  available={available} show={setPreview} imageUrl={id => taskUrl + "/images/" + id}
                  onRerun={prompt => rerun({ asset: asset.id, prompt })}
                  onAdopt={version => action(() => assetRequest(route, json("PUT", { version })))}
                  onUpload={photo => action(() => assetRequest(route + "/photo", { method: "POST", body: photo }))} />;
              })}</div>
          </> : <div className="studio-board-empty">
            <span className="studio-frame-icon" aria-hidden="true" />
            <h2>{active ? "正在准备素材" : "暂未取得素材清单"}</h2>
            <p>{active ? "剧本分析完成后，人物、场景和道具会显示在这里。" : "可以在生成设置里切换分析服务，再继续任务。"}</p>
          </div>}
        </section>
      </div>}
    </main>
    {preview && <Preview {...preview} onClose={() => setPreview(null)} />}
  </div>;
}
