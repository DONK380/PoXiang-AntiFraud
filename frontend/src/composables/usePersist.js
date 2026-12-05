const PREFIX = "poxiang.v5.";

export function loadState(key, fallback) {
  try {
    const raw = localStorage.getItem(PREFIX + key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (err) {
    return fallback;
  }
}

export function saveState(key, value) {
  try {
    localStorage.setItem(PREFIX + key, JSON.stringify(value));
  } catch (err) {
    /* 隐私模式 / 配额不足时忽略 */
  }
}

export function clearState(key) {
  try {
    localStorage.removeItem(PREFIX + key);
  } catch (err) {
    /* ignore */
  }
}
