// 复制封装：优先用异步剪贴板，失败回落 textarea + execCommand。
// 原来只在 ReportModal 里直接调 navigator.clipboard，非 https / 老浏览器会静默失败，
// 用户看不到任何反馈（点「复制」像没反应）。这里统一兜底。

export async function copyToClipboard(text) {
  const value = String(text || "");
  if (!value) return false;

  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch (err) {
      // 权限被拒或非安全上下文，继续走降级方案
    }
  }

  try {
    const area = document.createElement("textarea");
    area.value = value;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-9999px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    if (typeof area.setSelectionRange === "function") {
      area.setSelectionRange(0, value.length);
    }
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch (err) {
    return false;
  }
}
