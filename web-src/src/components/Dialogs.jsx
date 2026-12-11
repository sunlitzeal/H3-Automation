/* 原生 dialog 组件：素材主目录 / 局域网访问设置 / 槽位图片选择器 */
import { useEffect, useRef, useState } from "react";
import { useApp } from "../App";
import { assetRequest } from "../api";

export function AspectChoices({ options }) {
  const plain = options.filter(([value]) => !value.includes("@"));
  const tiers = options.filter(([value]) => value.includes("@"));
  const renderOption = ([value, label]) => <option key={value} value={value}>{label}</option>;
  return (
    <>
      <option value="">工作流默认</option>
      {plain.map(renderOption)}
      {tiers.length > 0 && <optgroup label="16:9 像素档（MP）">{tiers.map(renderOption)}</optgroup>}
    </>
  );
}

/* 素材主目录（原 assetDialog + assetForm） */
export function AssetDialog({ target, onClose, onSave }) {
  const { current } = useApp();
  const dlgRef = useRef(null);
  const [path, setPath] = useState("");
  const [feedback, setFeedback] = useState("");
  const [browseBusy, setBrowseBusy] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const d = dlgRef.current;
    if (!d) return;
    if (target) {
      setPath(target.file ? "" : current?.asset_directory || "");
      setFeedback("");
      if (!d.open) d.showModal();
    } else if (d.open) d.close();
  }, [target]);

  if (!target) return <dialog id="assetDialog" ref={dlgRef} aria-labelledby="assetTitle"></dialog>;

  const isFile = !!target.file;
  const name = isFile ? target.file.name : (current?.storyboard?.title || target.pid);

  const browse = async () => {
    setBrowseBusy(true);
    try {
      const result = await assetRequest("/api/config/pick-folder", { method: "POST" });
      if (result.path) setPath(result.path);
    } catch (error) { setFeedback(error.message); }
    finally { setBrowseBusy(false); }
  };

  const submit = async e => {
    e.preventDefault();
    setSaving(true);
    try {
      await onSave(target, path);
      onClose();
    } catch (error) { setFeedback(error.message); }
    finally { setSaving(false); }
  };

  return (
    <dialog id="assetDialog" ref={dlgRef} aria-labelledby="assetTitle">
      <form id="assetForm" onSubmit={submit}>
        <h2 id="assetTitle">{name} · 素材主目录</h2>
        <p>选择这份剧本自己的文件夹，工作台会读取其中的「人物」「场景」「道具」，也支持放在「素材」子目录中。</p>
        <label htmlFor="assetPath">本机文件夹路径</label>
        <div className="asset-path-row">
          <input id="assetPath" type="text" required autoComplete="off" spellCheck="false"
                 value={path} onChange={e => setPath(e.target.value)} />
          <button className="mini-btn" id="browseAssets" type="button"
                  onClick={browse} disabled={browseBusy}>浏览…</button>
        </div>
        <p id="assetFeedback" role="status">{feedback}</p>
        <div className="asset-actions">
          <button className="mini-btn" id="cancelAssets" type="button" onClick={onClose}>取消</button>
          <button className="primary" id="saveAssets" type="submit" disabled={saving}>
            {isFile ? "导入并配图" : "保存本剧本目录"}</button>
        </div>
      </form>
    </dialog>
  );
}

/* 局域网访问设置（原 accessDialog） */
export function AccessDialog({ open, access, onClose, onToggle }) {
  const dlgRef = useRef(null);
  const [feedback, setFeedback] = useState("");

  useEffect(() => {
    const d = dlgRef.current;
    if (!d) return;
    if (open) { setFeedback(""); if (!d.open) d.showModal(); }
    else if (d.open) d.close();
  }, [open]);

  const toggle = async e => {
    const enabled = e.target.checked;
    const res = await onToggle(enabled);
    setFeedback(res.msg);
  };

  const copyLanUrl = async () => {
    try {
      await navigator.clipboard.writeText(access.lan_url);
      setFeedback("局域网地址已复制");
    } catch {
      setFeedback("请选择上方地址并手动复制");
    }
  };

  return (
    <dialog id="accessDialog" ref={dlgRef} aria-labelledby="accessTitle"
            onClose={onClose}>
      <h2 id="accessTitle">局域网访问设置</h2>
      {access.lan_url ? (
        <p>当前访问地址 <code id="lanUrl">{access.lan_url}</code>{" "}
          <button type="button" className="mini-btn" onClick={copyLanUrl}>复制地址</button>
        </p>
      ) : <p>暂未检测到可用的局域网地址。</p>}
      <p>关闭时，其他电脑可以查看项目、分镜和成片。</p>
      <label><input type="checkbox" id="remoteWrite" checked={access.allow_remote}
                    onChange={toggle} /> 允许局域网电脑操作工作台</label>
      <p>开启后，同网段访客可导入、生成、修改和删除项目。访问权限仅可在本机设置。</p>
      <p id="accessFeedback" role="status">{feedback}</p>
      <form method="dialog"><button className="mini-btn">完成</button></form>
    </dialog>
  );
}

/* 槽位图片选择器（原 pickImage / renderPickGrid / applySlotImage / clearSlotImage） */
export function PickImage({ ctx, groups, thumbUrl, onPick, onClear }) {
  const order = ["人物", "场景", "道具", "其他"];
  const tabs = order.filter(k => groups[k]);
  const [tab, setTab] = useState(tabs[0] || "其他");
  const [q, setQ] = useState("");
  const [preview, setPreview] = useState("");
  const [previewFailed, setPreviewFailed] = useState(false);
  const backButton = useRef(null);
  const previewTrigger = useRef(null);
  const { gid, slot, needName, curFile } = ctx;
  let list = groups[tab] || [];
  const query = q.trim().toLowerCase();
  if (query) list = list.filter(a =>
    a.name.toLowerCase().includes(query) || a.stem.toLowerCase().includes(query));

  useEffect(() => {
    if (preview) backButton.current?.focus();
    else previewTrigger.current?.focus();
  }, [preview]);

  return (
    <>
      {preview && (
        <section className="pick-preview" aria-label="素材大图预览" onKeyDown={e => {
          if (e.key === "Escape") {
            e.stopPropagation();
            setPreview("");
          }
        }}>
          <div className="pick-preview-head">
            <button ref={backButton} type="button" className="mini-btn" onClick={() => setPreview("")}>返回选图</button>
            <strong>{preview}</strong>
          </div>
          {previewFailed ? <p className="warn" role="status">图片加载失败</p> : (
            <img className="pick-preview-image" src={thumbUrl(preview) + "&original=1"} alt={preview}
                 onError={() => setPreviewFailed(true)} />
          )}
        </section>
      )}
      <div hidden={Boolean(preview)}>
        <div className="pick-info">
          为 <b>{gid}</b> 的 <b>槽{slot}</b>（{needName}）指定图片
          {curFile
            ? <><br /><span className="dim sm">当前：{curFile}</span></>
            : <><br /><span className="warn sm">当前未匹配</span></>}
        </div>
        <div className="pick-tabs">
          {tabs.map(t => (
            <button key={t} className={"ptab" + (t === tab ? " active" : "")}
                    onClick={() => setTab(t)}>{t} ({groups[t].length})</button>
          ))}
        </div>
        <input type="text" className="pick-search" placeholder="搜索素材名…"
               value={q} onChange={e => setQ(e.target.value)} />
        <div className="pick-grid">
          {list.length
            ? list.map(a => (
              <PickItem key={a.name} a={a} curFile={curFile} thumbUrl={thumbUrl} onPick={onPick}
                onPreview={event => {
                  previewTrigger.current = event.currentTarget;
                  setPreviewFailed(false);
                  setPreview(a.name);
                }} />
            ))
            : <p className="dim">没有匹配的素材</p>}
        </div>
        <div className="pick-foot">
          <button onClick={() => onClear()}>清除指定（恢复自动）</button>
        </div>
      </div>
    </>
  );
}

function PickItem({ a, curFile, thumbUrl, onPick, onPreview }) {
  const [miss, setMiss] = useState(false);
  const pick = () => onPick(a.name);
  return (
    <div className="pick-tile">
      <button type="button" className={"pick-item" + (a.name === curFile ? " cur" : "")}
           aria-label={"选择 " + a.name} title={a.name} onClick={pick}>
        <span className={"pick-img" + (miss ? " miss" : "")}>
          {!miss ? (
            <img loading="lazy" width="100" height="100" src={thumbUrl(a.name)} alt={a.name}
                 onError={() => setMiss(true)} />
          ) : null}
        </span>
        <span className="pick-name">{a.name}</span>
        {a.name === curFile ? <span className="pick-cur">当前</span> : null}
      </button>
      <button type="button" className="mini-btn pick-preview-button"
              aria-label={"查看大图 " + a.name} onClick={onPreview}>查看大图</button>
    </div>
  );
}
