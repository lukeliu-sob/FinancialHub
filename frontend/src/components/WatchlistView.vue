<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { ApiError, fetchMarketView, refreshIntelligence } from "../services/apiClient";
import type { BeginnerMarketView } from "../types/api";

const props = defineProps<{
  watchlist: string[];
  apiToken: string;
}>();

const emit = defineEmits<{
  (e: "open-symbol", symbol: string): void;
  (e: "add-symbol", symbol: string): void;
  (e: "remove-symbol", symbol: string): void;
  (e: "auth-required"): void;
}>();

interface WatchlistEntry {
  symbol: string;
  loading: boolean;
  error: string | null;
  view: BeginnerMarketView | null;
}

const newSymbol = ref("");
const entries = ref<Record<string, WatchlistEntry>>({});
const refreshingAll = ref(false);

async function loadOne(symbol: string) {
  entries.value[symbol] = {
    symbol,
    loading: true,
    error: null,
    view: entries.value[symbol]?.view ?? null,
  };
  try {
    const resp = await fetchMarketView(symbol, "beginner", props.apiToken);
    if (resp.mode === "beginner") {
      entries.value[symbol] = {
        symbol,
        loading: false,
        error: null,
        view: resp,
      };
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      emit("auth-required");
    }
    entries.value[symbol] = {
      symbol,
      loading: false,
      error: err instanceof Error ? err.message : String(err),
      view: null,
    };
  }
}

async function loadAll() {
  for (const sym of props.watchlist) {
    await loadOne(sym);
  }
}

async function handleRefreshAll() {
  refreshingAll.value = true;
  try {
    for (const sym of props.watchlist) {
      try {
        await refreshIntelligence({ symbol: sym, limitPerSource: 10 }, props.apiToken);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          emit("auth-required");
          break;
        }
      }
      await loadOne(sym);
    }
  } finally {
    refreshingAll.value = false;
  }
}

function handleAdd() {
  const cleaned = newSymbol.value.trim().toUpperCase();
  if (!cleaned) return;
  emit("add-symbol", cleaned);
  newSymbol.value = "";
}

function primaryStatus(view: BeginnerMarketView | null): string {
  if (!view || !view.health_cards.length) return "neutral";
  if (view.health_cards.some((c) => c.status === "caution")) return "caution";
  if (view.health_cards.some((c) => c.status === "watch")) return "watch";
  if (view.health_cards.some((c) => c.status === "healthy")) return "healthy";
  return "neutral";
}

watch(
  () => [...props.watchlist],
  (list) => {
    for (const key of Object.keys(entries.value)) {
      if (!list.includes(key)) {
        delete entries.value[key];
      }
    }
    for (const sym of list) {
      if (!entries.value[sym]) {
        void loadOne(sym);
      }
    }
  }
);

watch(
  () => props.apiToken,
  () => {
    void loadAll();
  }
);

onMounted(() => {
  void loadAll();
});
</script>

<template>
  <section class="dashboard-section">
    <div class="hero-card">
      <div>
        <span class="mode-pill">Watchlist</span>
        <h2>我的关注</h2>
        <p class="plain-summary">
          集中跟踪自选美股、港股与 A 股的最新行情、健康评估状态与关联新闻数，点击任意卡片进入详情分析。
        </p>
      </div>
      <div class="hero-actions">
        <button type="button" class="btn-primary" :disabled="refreshingAll || watchlist.length === 0" @click="handleRefreshAll">
          {{ refreshingAll ? "刷新中..." : "刷新全部自选与新闻" }}
        </button>
      </div>
    </div>

    <div class="panel">
      <form class="watchlist-add-form" @submit.prevent="handleAdd">
        <input
          v-model="newSymbol"
          class="text-input"
          placeholder="添加标的代码，例如 NVDA.US / 0700.HK / 600519.SHG"
          aria-label="添加自选标的"
        />
        <button type="submit" class="btn-secondary" :disabled="!newSymbol.trim()">添加到关注</button>
      </form>
    </div>

    <div v-if="watchlist.length === 0" class="panel muted">
      当前还没有关注的标的，请在上方输入 CanonicalSymbol 添加。
    </div>

    <div v-else class="watchlist-grid">
      <article
        v-for="sym in watchlist"
        :key="sym"
        class="watchlist-card"
        :class="`status-${primaryStatus(entries[sym]?.view ?? null)}`"
      >
        <div class="watchlist-card-head">
          <button type="button" class="symbol-link" @click="emit('open-symbol', sym)">
            {{ sym }}
          </button>
          <button
            type="button"
            class="btn-ghost"
            :aria-label="`移除 ${sym}`"
            @click="emit('remove-symbol', sym)"
          >
            移除
          </button>
        </div>

        <div v-if="entries[sym]?.loading" class="muted">加载行情中...</div>
        <div v-else-if="entries[sym]?.error" class="watchlist-error">{{ entries[sym].error }}</div>
        <template v-else-if="entries[sym]?.view">
          <div class="watchlist-price-row">
            <span class="watchlist-price">
              {{
                entries[sym].view!.latest_price !== null
                  ? entries[sym].view!.latest_price!.toFixed(2)
                  : "—"
              }}
            </span>
            <span
              v-if="entries[sym].view!.price_change_pct !== null"
              class="price-delta"
              :class="entries[sym].view!.price_change_pct! >= 0 ? 'up' : 'down'"
            >
              {{ entries[sym].view!.price_change_pct! >= 0 ? "+" : "" }}{{ entries[sym].view!.price_change_pct!.toFixed(2) }}%
            </span>
          </div>
          <p class="watchlist-summary">{{ entries[sym].view!.plain_summary }}</p>
          <div class="watchlist-meta">
            <span>关联新闻 {{ entries[sym].view!.intelligence_feed.length }} 条</span>
            <button type="button" class="link-btn" @click="emit('open-symbol', sym)">查看详情 →</button>
          </div>
        </template>
      </article>
    </div>
  </section>
</template>
