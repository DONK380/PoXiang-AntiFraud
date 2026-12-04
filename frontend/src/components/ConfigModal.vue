<script setup>
import { modelConfig, uiState, closeConfig, clearConfig, maskedKey } from "../composables/useConfig";
</script>

<template>
  <div v-if="uiState.configOpen" class="mask" @click.self="closeConfig">
    <div class="dialog">
      <div class="head">
        <h3 style="margin: 0">统一模型配置</h3>
        <button class="btn ghost" style="padding: 4px 10px" @click="closeConfig">✕</button>
      </div>

      <p class="dim" style="font-size: 12.5px; margin: 8px 0 14px">
        配置后所有页面共用；留空即走演示模式（RAG 模板 + 模拟告警）。Key 只存在本机 localStorage，不写日志、不入库。
      </p>

      <label class="field">API Key</label>
      <input v-model="modelConfig.apiKey" type="password" placeholder="sk-...（留空 = 演示模式）" />

      <div class="grid two" style="margin-top: 12px; gap: 12px">
        <div>
          <label class="field">Base URL</label>
          <input v-model="modelConfig.baseUrl" type="url" placeholder="https://api.deepseek.com/v1" />
        </div>
        <div>
          <label class="field">Model</label>
          <input v-model="modelConfig.model" type="text" placeholder="deepseek-chat" />
        </div>
      </div>

      <div class="status">
        <span class="tag" :class="modelConfig.apiKey ? 'ok' : 'warn'">
          {{ modelConfig.apiKey ? `已配置 ${maskedKey()}` : "演示模式（无 Key）" }}
        </span>
      </div>

      <div style="display: flex; justify-content: space-between; margin-top: 18px">
        <button class="btn ghost" @click="clearConfig">清空 Key</button>
        <button class="btn primary" @click="closeConfig">保存并关闭</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mask {
  position: fixed;
  inset: 0;
  background: rgba(3, 7, 14, 0.72);
  backdrop-filter: blur(4px);
  z-index: 60;
  display: grid;
  place-items: center;
  padding: 20px;
}

.dialog {
  width: min(520px, 100%);
  background: linear-gradient(180deg, #121d31, #0b1422);
  border: 1px solid var(--border-strong);
  border-radius: 16px;
  padding: 20px;
  box-shadow: 0 30px 80px rgba(0, 0, 0, 0.55);
}

.head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.status {
  margin-top: 14px;
}
</style>
