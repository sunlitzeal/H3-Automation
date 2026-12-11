/* 共享工具与 API 帮助函数 */

export const aspectOptions = presets => Object.entries(presets || {}).map(
  ([value, [orientation, width, height]]) => {
    const [ratio, tier] = value.split("@");
    const size = `${width}×${height}`;
    const label = tier ? `${tier} 档 · ${size} · 实际 ${(width * height / 1e6).toFixed(2)} MP`
      : `${ratio} ${orientation} · ${size}`;
    return [value, label];
  }
);

export const stLabel = s => ({
  done: "完成", running: "运行中", sampling: "采样中", error: "出错",
  idle: "待跑", stopped: "已停止", timeout: "超时",
  qc_failed: "质检失败", pending: "待跑",
}[s] || "待跑");

export const stClass = s => ({
  done: "ok", running: "run", sampling: "run",
  qc_failed: "warn", error: "err",
}[s] || "");

export const fmtSize = bytes => {
  if (!bytes) return "0";
  const mb = bytes / 1048576;
  if (mb >= 1024) return (mb / 1024).toFixed(2) + " GB";
  return mb.toFixed(1) + " MB";
};

export const KIND_LABEL = { final: "成片", pre: "一采", pre_face: "修脸前" };
export const KIND_ORDER = ["final", "pre", "pre_face"];

export const videoLabel = no => no ? "视频 " + String(no).padStart(2, "0") : "未分组视频";
export const shotTitle = g => g.desc || g.title || g.id;
export const shotNumber = g => g.shot_nos?.length ? "镜头 " + g.shot_nos.join("+") : g.id;
export const gid2id = s => String(s).replace(/[^A-Za-z0-9]/g, "_");

export const videoUrl = s =>
  `/api/video?subfolder=${encodeURIComponent(s.subfolder || "")}&filename=${encodeURIComponent(s.filename || "")}`;

export async function assetRequest(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options });
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || "素材目录操作失败");
  return result;
}
