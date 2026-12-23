/* 顶栏：品牌 / 折叠按钮 / 访问设置 / ComfyUI 状态 */
import { useApp } from "../App";

export function Header() {
  const {
    paneCollapsed, setPaneCollapsed, comfy, badge, access, setAccessDlgOpen, classicMode,
    stopComfy,
  } = useApp();

  return (
    <header>
      <div className="brand">
        <button className="pane-toggle" id="paneToggle"
                onClick={() => setPaneCollapsed(c => !c)}
                aria-label={paneCollapsed ? "展开项目栏" : "折叠项目栏"}
                aria-expanded={!paneCollapsed} title="折叠/展开项目栏">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M4 6h16M4 12h16M4 18h10" stroke="currentColor" strokeWidth="1.8"
                  strokeLinecap="round"/>
          </svg>
        </button>
        <svg className="logo-mark" width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <rect x="2" y="5" width="14" height="14" rx="2.5" stroke="currentColor" strokeWidth="1.6"/>
          <path d="M16 10.5l6-3.5v10l-6-3.5" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round"/>
          <circle cx="6.5" cy="9.5" r="1.2" fill="currentColor"/>
          <circle cx="11.5" cy="9.5" r="1.2" fill="currentColor"/>
        </svg>
        <span className="brand-text">剧本流水线</span>
        <span className="sub">MiniMax H3 导演台</span>
      </div>
      <div className="header-right">
        {access.director_split && <a className="mini-btn director-switch"
          href={classicMode ? "/" : "/?mode=classic"}>
          {classicMode ? "新版导演台" : "旧版导演台"}
        </a>}
        {access.script_generation && <a className="mini-btn script-entry" href="/?mode=script">独立出图</a>}
        {access.local ? (
          <button id="accessSettings" className="mini-btn" type="button"
                  onClick={() => setAccessDlgOpen(true)}>访问设置</button>
        ) : null}
        <span id="accessBadge" className="dim sm" role="status">{badge}</span>
        <div id="comfyStatus" className={"comfy-status " + comfy.cls}
             role="status" aria-live="polite">{comfy.txt}</div>
        {access.local && <button className="mini-btn comfy-stop" type="button"
          onClick={stopComfy} disabled={comfy.cls !== "ok"}>关闭 ComfyUI</button>}
      </div>
    </header>
  );
}
