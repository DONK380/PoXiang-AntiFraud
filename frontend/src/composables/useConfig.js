import { reactive, watch } from "vue";

const STORAGE_KEY = "poxiang.model.config";

function load() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
  } catch (err) {
    return {};
  }
}

const saved = load();

/** 全局统一的模型配置：所有页面共用，Honeypot 请求时自动带上 */
export const modelConfig = reactive({
  apiKey: saved.apiKey || "",
  baseUrl: saved.baseUrl || "https://api.deepseek.com/v1",
  model: saved.model || "deepseek-chat"
});

export const uiState = reactive({ configOpen: false });

watch(
  modelConfig,
  (value) => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
    } catch (err) {
      /* 隐私模式忽略 */
    }
  },
  { deep: true }
);

export function openConfig() {
  uiState.configOpen = true;
}

export function closeConfig() {
  uiState.configOpen = false;
}

export function clearConfig() {
  modelConfig.apiKey = "";
  modelConfig.baseUrl = "https://api.deepseek.com/v1";
  modelConfig.model = "deepseek-chat";
}

export function maskedKey() {
  const key = modelConfig.apiKey.trim();
  if (!key) return "";
  return key.length <= 8 ? "已配置" : `${key.slice(0, 4)}…${key.slice(-4)}`;
}
