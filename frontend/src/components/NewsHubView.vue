<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ApiError, fetchIntelligence, refreshIntelligence, safeHref } from "../services/apiClient";
import type {
  CredibilityTier,
  IntelligenceListResponse,
  IntelligenceRefreshResponse,
} from "../types/api";
import CredibilityBadge from "./CredibilityBadge.vue";

const props = defineProps<{
  apiToken: string;
}>();

const emit = defineEmits<{
  (e: "open-symbol", symbol: string): void;
  (e: "update-count", total: number): void;
  (e: "auth-required"): void;
}>();

const selectedTier = ref<CredibilityTier | "ALL">("ALL");
const selectedSource = ref<string>("ALL");
const keyword = ref<string>("");

const listData = ref<IntelligenceListResponse | null>(null);
const loading = ref(false);
const refreshing = ref(false);
const errorMsg = ref<string | null>(null);
const refreshBanner = ref<IntelligenceRefreshResponse | null>(null);

let controller: AbortController | null = null;
let reqSeq = 0;

const filteredItems = computed(() => {
  const items = listData.value?.items ?? [];
  const q = keyword.value.trim().toLowerCase();
  if (!q) return items;
  return items.filter(
    (item) =>
      item.title.toLowerCase().includes(q) ||
      item.snippet.toLowerCase().includes(q) ||
      item.source_id.toLowerCase().includes(q) ||
      item.related_symbols.some((sym) => sym.toLowerCase().includes(q))
  );
});

const tierCounts = computed(() => ({
  ALL: listData.value?.total_cached ?? 0,
  T1_OFFICIAL: listData.value?.tier_counts?.T1_OFFICIAL ?? 0,
  T2_MEDIA: listData.value?.tier_counts?.T2_MEDIA ?? 0,
  T3_SOCIAL: listData.value?.tier_counts?.T3_SOCIAL ?? 0,
}));

const sourceOptions = computed(() => listData.value?.available_sources ?? []);

async function loadNews() {
  controller?.abort();
  controller = new AbortController();
  const seq = ++reqSeq;
  loading.value = true;
  errorMsg.value = null;

  try {
    const resp = await fetchIntelligence(
      {
        tier: selectedTier.value === "ALL" ? null : selectedTier.value,
        sourceId: selectedSource.value === "ALL" ? null : selectedSource.value,
        limit: 100,
      },
      props.apiToken,
      controller.signal
    );
    if (seq !== reqSeq) return;
    listData.value = resp;
    emit("update-count", resp.total_cached);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    if (seq !== reqSeq) return;
    if (err instanceof ApiError && err.status === 401) {
      emit("auth-required");
    }
    errorMsg.value = err instanceof Error ? err.message : String(err);
  } finally {
    if (seq === reqSeq) {
      loading.value = false;
    }
  }
}

async function handleRefresh() {
  refreshing.value = true;
  errorMsg.value = null;
  refreshBanner.value = null;
  try {
    const result = await refreshIntelligence({ limitPerSource: 20 }, props.apiToken);
    refreshBanner.value = result;
    await loadNews();
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      emit("auth-required");
    }
    errorMsg.value = err instanceof Error ? err.message : String(err);
  } finally {
    refreshing.value = false;
  }
}

function selectTier(tier: CredibilityTier | "ALL") {
  selectedTier.value = tier;
  void loadNews();
}

function handleSourceChange() {
  void loadNews();
}

watch(
  () => props.apiToken,
  () => {
    void loadNews();
  }
);

onMounted(() => {
  void loadNews();
});
</script>

<template>
  <section class="dashboard-section">
    <div class="hero-card">
      <div>
        <span class="mode-pill pro">Intelligence Hub</span>
        <h2>Global Financial News Hub</h2>
        <p class="plain-summary">
          Aggregates T1 official sources (Fed and others), T2 established media (Sina 7x24 / EODHD / CNBC) and T3 social views (Hacker News / Zhihu), grouped by credibility tier.
        </p>
      </div>
      <div class="hero-actions">
        <button type="button" class="btn-primary" :disabled="refreshing" @click="handleRefresh">
          {{ refreshing ? "Collecting..." : "Refresh now" }}
        </button>
      </div>
    </div>

    <div v-if="refreshBanner" class="info-banner" role="status">
      <strong>Refresh complete:</strong>
      {{ refreshBanner.items_persisted }} new items stored, {{ refreshBanner.duplicates_skipped }} duplicates skipped.
      <span class="muted">
        ({{ refreshBanner.reports.filter((r) => r.status === "ok").length }}/{{ refreshBanner.reports.length }} sources succeeded)
      </span>
    </div>

    <div v-if="errorMsg" class="error-banner" role="alert">
      <strong>Load failed:</strong> {{ errorMsg }}
    </div>

    <div class="panel filter-panel">
      <div class="tier-tabs" role="tablist" aria-label="Filter by credibility tier">
        <button
          type="button"
          class="chip"
          :class="{ active: selectedTier === 'ALL' }"
          @click="selectTier('ALL')"
        >
          All ({{ tierCounts.ALL }})
        </button>
        <button
          type="button"
          class="chip"
          :class="{ active: selectedTier === 'T1_OFFICIAL' }"
          @click="selectTier('T1_OFFICIAL')"
        >
          T1 Official ({{ tierCounts.T1_OFFICIAL }})
        </button>
        <button
          type="button"
          class="chip"
          :class="{ active: selectedTier === 'T2_MEDIA' }"
          @click="selectTier('T2_MEDIA')"
        >
          T2 Media ({{ tierCounts.T2_MEDIA }})
        </button>
        <button
          type="button"
          class="chip"
          :class="{ active: selectedTier === 'T3_SOCIAL' }"
          @click="selectTier('T3_SOCIAL')"
        >
          T3 Social ({{ tierCounts.T3_SOCIAL }})
        </button>
      </div>

      <div class="filter-controls">
        <select v-model="selectedSource" class="select-input" aria-label="Filter by source" @change="handleSourceChange">
          <option value="ALL">All sources</option>
          <option v-for="src in sourceOptions" :key="src" :value="src">{{ src }}</option>
        </select>

        <input
          v-model="keyword"
          type="search"
          class="text-input"
          placeholder="Search titles, summaries or symbols..."
          aria-label="Keyword search"
        />
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Intelligence feed</h3>
        <span class="muted">Showing {{ filteredItems.length }} items</span>
      </div>

      <div v-if="loading" class="loading-box" aria-live="polite" aria-busy="true">
        Loading news...
      </div>

      <div v-else-if="filteredItems.length === 0" class="muted">
        No news matches the current filters. Click "Refresh now" at the top right to pull the latest items.
      </div>

      <ul v-else class="intel-list">
        <li v-for="(item, idx) in filteredItems" :key="`${item.source_id}-${item.published_at}-${idx}`" class="intel-item">
          <div class="intel-top">
            <CredibilityBadge :badge="item.credibility_badge" />
            <span class="source-pill">{{ item.source_id }}</span>
            <span class="intel-meta">UTC: {{ item.published_at }}</span>
          </div>
          <h4>
            <a
              v-if="safeHref(item.url)"
              :href="safeHref(item.url)!"
              target="_blank"
              rel="noopener noreferrer"
            >
              {{ item.title }}
            </a>
            <span v-else>{{ item.title }}</span>
          </h4>
          <p v-if="item.snippet" class="intel-snippet">{{ item.snippet }}</p>
          <div v-if="item.related_symbols.length" class="symbol-tags">
            <button
              v-for="sym in item.related_symbols"
              :key="sym"
              type="button"
              class="symbol-tag"
              @click="emit('open-symbol', sym)"
            >
              {{ sym }}
            </button>
          </div>
        </li>
      </ul>
    </div>
  </section>
</template>
