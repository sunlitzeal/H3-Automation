/* 详情区：标题 / 选项卡 / 三个 tab 内容 */
import { useRef } from "react";
import { useApp } from "../App";
import { BoardWall } from "./BoardWall";
import { GenPanel } from "./GenPanel";
import { ExportPanel } from "./ExportPanel";
import { ImportTask } from "./ImportTask";
import { ProjectAudio } from "./ProjectAudio";

const TABS = [
  { id: "board", label: "分镜墙" },
  { id: "audio", label: "导入音频" },
  { id: "gen", label: "生成进度" },
  { id: "export", label: "合成导出" },
];

export function Detail() {
  const { current, tab, setTab, access, setAssetDlg, updatingStoryboard, updateStoryboard, projectImport } = useApp();
  const storyboardInput = useRef(null);

  const onTabKey = e => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const btns = [...document.querySelectorAll("#detail .tab")];
    const i = btns.indexOf(e.currentTarget);
    const next = btns[(i + (e.key === "ArrowRight" ? 1 : btns.length - 1)) % btns.length];
    next.focus();
    next.click();
  };

  return (
    <section id="detail" className={current ? "" : "hidden"} aria-label="项目详情">
      <div className="detail-head">
        <h1 id="projTitle">{current ? (current.storyboard?.title || current.id) : ""}</h1>
        {current && access.local ? (
          <button id="assetSettings" className="mini-btn" type="button"
                  onClick={() => setAssetDlg({ pid: current.id })}>本剧本素材目录</button>
        ) : null}
        {current?.storyboard?.format === "h3_markdown" && access.can_write ? (
          <>
            <input ref={storyboardInput} type="file" accept=".md,text/markdown" hidden
                   onChange={event => {
                     const file = event.target.files[0];
                     event.target.value = "";
                     if (file) updateStoryboard(current.id, file);
                   }} />
            <button className="mini-btn" type="button" disabled={current.running || updatingStoryboard}
                    title="选择新版分镜 Markdown，保留未变更分组的视频"
                    onClick={() => storyboardInput.current.click()}>
              {updatingStoryboard ? "正在更新…" : "更新分镜"}
            </button>
          </>
        ) : null}
        <div id="projMeta" className="meta"></div>
      </div>
      {projectImport && <ImportTask key={projectImport.id} task={projectImport} />}

      <nav className="tabs" role="tablist" aria-label="视图切换">
        {TABS.filter(t => t.id !== "audio" || access.can_write).map(t => (
          <button key={t.id} id={"view-" + t.id} data-tab={t.id}
                  className={"tab" + (tab === t.id ? " active" : "")}
                  role="tab" aria-selected={tab === t.id}
                  aria-controls={"tab-" + t.id} tabIndex={tab === t.id ? 0 : -1}
                  onClick={() => setTab(t.id)} onKeyDown={onTabKey}>
            {t.id === "audio" && current?.audio ? "项目音频" : t.label}
          </button>
        ))}
      </nav>

      <div id="tab-board" className={"tabbody" + (tab === "board" ? "" : " hidden")}
           role="tabpanel" aria-labelledby="view-board">
        {current ? <BoardWall /> : null}
      </div>
      {current && access.can_write && tab === "audio" &&
        <div id="tab-audio" className="tabbody" role="tabpanel" aria-labelledby="view-audio">
          <ProjectAudio key={current.id} />
        </div>}
      <div id="tab-gen" className={"tabbody" + (tab === "gen" ? "" : " hidden")}
           role="tabpanel" aria-labelledby="view-gen">
        {current ? <GenPanel /> : null}
      </div>
      <div id="tab-export" className={"tabbody" + (tab === "export" ? "" : " hidden")}
           role="tabpanel" aria-labelledby="view-export">
        {current ? <ExportPanel /> : null}
      </div>
    </section>
  );
}
