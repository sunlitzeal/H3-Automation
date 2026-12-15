import { useApp } from "../App";

const STATUS = {
  queued: "配图任务排队中",
  planning: "正在分析剧本并拆分镜",
  generating: "正在自动生成并挂图",
  done: "素材已自动挂图",
  partial: "部分素材待处理",
  interrupted: "等待继续自动配图",
  error: "自动配图暂停",
};
const RETRYABLE = new Set(["partial", "interrupted", "error"]);

export function ImportTask({ task, compact = false }) {
  const { importing, retryAutomaticImport } = useApp();
  const pending = task.status === "queued" || task.status === "planning" || task.status === "generating";
  return <section className={"director-import-task" + (compact ? " director-import-task-compact" : "")}
    data-status={task.status} aria-label={compact ? task.title : "自动配图进度"}>
    <div className="director-import-info" role="status">
      <strong>{compact ? task.title : "自动配图"}</strong>
      <span>{STATUS[task.status] || "正在处理"}
        {task.total > 0 && <b> {task.mounted} / {task.total}</b>}
      </span>
      {task.current_asset && <span>正在处理 {task.current_asset}</span>}
      {task.notice && <span>{task.notice}</span>}
      {task.error && <span className="director-import-error">{task.error}</span>}
      {task.illustrative > 0 && <span>{task.illustrative} 张设备图为生成示意，可替换为实拍图。</span>}
    </div>
    {pending && task.total > 0 && <progress aria-label="素材挂图进度" value={task.mounted} max={task.total} />}
    <div className="director-import-actions">
      {RETRYABLE.has(task.status) && <button type="button" className="mini-btn" disabled={importing}
        onClick={() => retryAutomaticImport(task)}>继续配图</button>}
      <a className="mini-btn" href={"/?mode=script&job=" + encodeURIComponent(task.id)}>
        {compact ? "查看任务" : "素材与版本"}
      </a>
    </div>
  </section>;
}
