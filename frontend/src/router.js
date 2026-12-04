import { createRouter, createWebHistory } from "vue-router";

import HomeView from "./views/HomeView.vue";
import LivenessView from "./views/LivenessView.vue";
import HoneypotView from "./views/HoneypotView.vue";
import EvidenceView from "./views/EvidenceView.vue";
import CloudView from "./views/CloudView.vue";

const routes = [
  { path: "/", name: "home", component: HomeView, meta: { title: "总览" } },
  { path: "/liveness", name: "liveness", component: LivenessView, meta: { title: "活体鉴伪" } },
  { path: "/honeypot", name: "honeypot", component: HoneypotView, meta: { title: "AI 蜜罐" } },
  { path: "/evidence", name: "evidence", component: EvidenceView, meta: { title: "司法举证" } },
  { path: "/cloud", name: "cloud", component: CloudView, meta: { title: "云原生观测台" } }
];

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 };
  }
});

router.afterEach((to) => {
  document.title = to.meta?.title
    ? `${to.meta.title} · 破相 PoXiang`
    : "破相 PoXiang · AIGC 反诈鉴伪与反制系统";
});

export default router;
