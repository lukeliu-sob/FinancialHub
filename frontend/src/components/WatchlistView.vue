<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import CredibilityBadge from "./CredibilityBadge.vue";
import InstrumentSearch from "./InstrumentSearch.vue";
import { ApiError, fetchMarketView, fetchWatchlistFocus, refreshIntelligence, safeHref } from "../services/apiClient";
import type { BeginnerMarketView, WatchlistFocusResponse } from "../types/api";
import { FOCUS_WINDOW_SIZE, canRotate, nextWindowStart, rotateWindow } from "../utils/pagination";
import { sourceDisplayName } from "../utils/newsSources";

const props = defineProps<{
  watchlist: string[];
  names?: Record<string, string>;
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

const entries = ref<Record<string, WatchlistEntry>>({});
const refreshingAll = ref(false);
const focus = ref<WatchlistFocusResponse | null>(null);
const focusLoading = ref(false);
const focusError = ref<string | null>(null);

// REQ-FH-030: show 5 Focus Items at a time; Refresh advances to the next 5 and wraps.
const focusStart = ref(0);
const focusCandidates = computed(() => focus.value?.items ?? []);
const visibleFocus = computed(() => rotateWindow(focusCandidates.value, focusStart.value, FOCUS_WINDOW_SIZE));
const focusCanRotate = computed(() => canRotate(focusCandidates.value.length, FOCUS_WINDOW_SIZE));

function rotateFocus() {
  focusStart.value = nextWindowStart(focusCandidates.value.length, focusStart.value, FOCUS_WINDOW_SIZE);
}

async function loadFocus() {
  focusLoading.value = true;
  focusError.value = null;
  try {
    focus.value = await fetchWatchlistFocus(props.apiToken);
    focusStart.value = 0;
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) emit("auth-required");
    focusError.value = err instanceof Error ? err.message : String(err);
  } finally {
    focusLoading.value = false;
  }
}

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
    void loadFocus();
  }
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
    void loadFocus();
  }
);

watch(
  () => props.apiToken,
  () => {
    void loadAll();
    void loadFocus();
  }
);

onMounted(() => {
  void loadAll();
  void loadFocus();
});
</script>

<template>
  <section class="dashboard-section">
    <div class="hero-card">
      <div>
        <h2>Watchlist</h2>
      </div>
      <div class="hero-actions">
        <button type="button" class="btn-primary" :disabled="refreshingAll || watchlist.length === 0" @click="handleRefreshAll">
          {{ refreshingAll ? "Refreshing..." : "Refresh all symbols and news" }}
        </button>
      </div>
    </div>

    <div class="panel">
      <div class="watchlist-add-form">
        <InstrumentSearch
          :api-token="apiToken"
          :watchlist="watchlist"
          id-prefix="watchlist-search"
          label="Find a product to add"
          placeholder="Search NASDAQ, HK or A-shares by name or code"
          @open-symbol="(sym) => emit('open-symbol', sym)"
          @add-symbol="(sym) => emit('add-symbol', sym)"
          @auth-required="emit('auth-required')"
        />
      </div>
    </div>

    <p v-if="watchlist.length === 0" class="panel muted empty-state">Search for a product above to start your Watchlist.</p>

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
          <span v-if="names?.[sym]" class="muted watchlist-name">{{ names[sym] }}</span>
          <button
            type="button"
            class="btn-ghost"
            :aria-label="`Remove ${sym}`"
            @click="emit('remove-symbol', sym)"
          >
            Remove
          </button>
        </div>

        <div v-if="entries[sym]?.loading" class="muted">Loading market data...</div>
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
          <div class="watchlist-meta">
            <span>{{ entries[sym].view!.intelligence_feed.length }} related news items</span>
            <button type="button" class="link-btn" @click="emit('open-symbol', sym)">View details →</button>
          </div>
        </template>
      </article>
    </div>

    <section v-if="watchlist.length" class="panel focus-panel" aria-labelledby="focus-heading">
      <div class="panel-head">
        <h3 id="focus-heading">You may want to focus on</h3>
        <button
          type="button"
          class="btn-secondary btn-sm"
          :disabled="!focusCanRotate"
          aria-controls="focus-list"
          @click="rotateFocus"
        >
          Refresh
        </button>
      </div>
      <p v-if="focusLoading && !focus" class="muted">Loading...</p>
      <p v-else-if="focusError" class="watchlist-error">{{ focusError }}</p>
      <p v-else-if="focus && focusCandidates.length === 0" class="muted empty-state">No recent news matches your Watchlist.</p>
      <ol v-else-if="focus" id="focus-list" class="intel-list focus-list" aria-live="polite">
        <li v-for="entry in visibleFocus" :key="entry.card.source_id + entry.card.published_at + entry.card.title" class="intel-item">
          <div class="intel-top">
            <CredibilityBadge :badge="entry.card.credibility_badge" />
            <button type="button" class="symbol-tag" @click="emit('open-symbol', entry.symbol)">{{ entry.symbol }}</button>
            <span v-if="entry.source_count > 1" class="source-pill">Reported by {{ entry.source_count }} sources</span>
            <span v-else class="source-pill" :title="entry.card.source_id">{{ sourceDisplayName(entry.card.source_id) }}</span>
            <span class="intel-meta">UTC: {{ entry.card.published_at }}</span>
          </div>
          <h4>
            <a v-if="safeHref(entry.card.url)" :href="safeHref(entry.card.url)!" target="_blank" rel="noopener noreferrer">
              {{ entry.card.title }}
            </a>
            <span v-else>{{ entry.card.title }}</span>
          </h4>
          <p class="focus-why muted">
            <template v-if="entry.score >= 1">Tagged with {{ entry.symbol }} by the source.</template>
            <template v-else>Matched: {{ entry.matched_terms.join(", ") }}</template>
          </p>
        </li>
      </ol>
    </section>
  </section>
</template>

