<script setup lang="ts">
import { ref, watch } from "vue";
import type { HealthResponse, NavSection } from "../types/api";

const props = defineProps<{
  activeSection: NavSection;
  newsCount: number | null;
  watchlistCount: number;
  health: HealthResponse | null;
  healthOnline: boolean;
  apiToken: string;
  authRequired: boolean;
  mobileOpen: boolean;
}>();

const emit = defineEmits<{
  (e: "select", section: NavSection): void;
  (e: "save-token", token: string): void;
  (e: "close-mobile"): void;
}>();

const tokenOpen = ref(false);
const draftToken = ref(props.apiToken);

watch(
  () => props.apiToken,
  (val) => {
    draftToken.value = val;
  }
);

watch(
  () => props.authRequired,
  (required) => {
    if (required) {
      tokenOpen.value = true;
    }
  }
);

function selectNav(section: NavSection) {
  emit("select", section);
  emit("close-mobile");
}

function submitToken() {
  emit("save-token", draftToken.value);
}
</script>

<template>
  <div v-if="mobileOpen" class="sidebar-backdrop" @click="emit('close-mobile')" />
  <aside class="sidebar" :class="{ open: mobileOpen }" aria-label="Main navigation">
    <div class="sidebar-brand">
      <div class="brand-mark">FH</div>
      <div>
        <div class="brand-title">FinancialHub</div>
        <div class="brand-sub">Terminal Workbench</div>
      </div>
    </div>

    <nav class="nav-list">
      <div class="nav-group-label">Workspace</div>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeSection === 'market' }"
        :aria-current="activeSection === 'market' ? 'page' : undefined"
        @click="selectNav('market')"
      >
        <span class="nav-icon" aria-hidden="true">◎</span>
        <span class="nav-label">Markets</span>
      </button>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeSection === 'news' }"
        :aria-current="activeSection === 'news' ? 'page' : undefined"
        @click="selectNav('news')"
      >
        <span class="nav-icon" aria-hidden="true">≡</span>
        <span class="nav-label">News Hub</span>
        <span v-if="newsCount !== null" class="nav-badge">{{ newsCount }}</span>
      </button>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeSection === 'search' }"
        :aria-current="activeSection === 'search' ? 'page' : undefined"
        @click="selectNav('search')"
      >
        <span class="nav-icon" aria-hidden="true">⌕</span>
        <span class="nav-label">Search</span>
      </button>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeSection === 'watchlist' }"
        :aria-current="activeSection === 'watchlist' ? 'page' : undefined"
        @click="selectNav('watchlist')"
      >
        <span class="nav-icon" aria-hidden="true">★</span>
        <span class="nav-label">Watchlist</span>
        <span class="nav-badge">{{ watchlistCount }}</span>
      </button>
    </nav>

    <div class="sidebar-footer">
      <div class="status-panel">
        <div class="status-row">
          <span class="status-dot" :class="healthOnline ? 'online' : 'offline'" />
          <span>API {{ healthOnline ? "online" : "offline" }}</span>
        </div>
        <div class="status-row muted">
          <span class="status-dot" :class="health?.llm_enabled ? 'online' : 'standby'" />
          <span>LLM {{ health?.llm_enabled ? "enabled" : "off (safe fallback)" }}</span>
        </div>
        <div v-if="health" class="status-row muted">
          <span class="status-dot" :class="health.auth_enabled ? 'warn' : 'standby'" />
          <span>Auth {{ health.auth_enabled ? "Bearer protected" : "open (local)" }}</span>
        </div>
      </div>

      <button
        type="button"
        class="token-toggle"
        :class="{ alert: authRequired }"
        :aria-expanded="tokenOpen"
        @click="tokenOpen = !tokenOpen"
      >
        <span>{{ authRequired ? "API token required" : "Connection & Token Settings" }}</span>
        <span>{{ tokenOpen ? "▾" : "▸" }}</span>
      </button>

      <form v-if="tokenOpen" class="token-form" @submit.prevent="submitToken">
        <input
          v-model="draftToken"
          type="password"
          placeholder="Cloud API Token"
          aria-label="Cloud API Token"
          autocomplete="off"
        />
        <button type="submit" class="btn-secondary btn-sm">Save &amp; reload</button>
      </form>
    </div>
  </aside>
</template>
