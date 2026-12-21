<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ApiError, fetchIntelligence, refreshIntelligence } from "../services/apiClient";
import type {
  CredibilityTier,
  IntelligenceListResponse,
  IntelligenceRefreshResponse,
} from "../types/api";
import NewsFeedList from "./NewsFeedList.vue";
import {
  MAX_SOURCE_FILTER_VALUES,
  NO_SOURCE_SELECTED_TEXT,
  SOURCE_MODE_OPTIONS,
  loadSourceFilter,
  saveSourceFilter,
  sortSourcesByName,
  sourceDisplayName,
  sourceFilterSummary,
  sourceMatchesKeyword,
  sourceQuery,
  tierShortLabel,
  toggleSource,
  type SourceFilter,
  type SourceMode,
} from "../utils/newsSources";

const props = defineProps<{
  apiToken: string;
}>();

const emit = defineEmits<{
  (e: "open-symbol", symbol: string): void;
  (e: "update-count", total: number): void;
  (e: "auth-required"): void;
}>();

const selectedTier = ref<CredibilityTier | "ALL">("ALL");
function browserStorage(): Storage | null {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}

// REQ-FH-038: include/exclude source filter, kept in localStorage.
const sourceFilter = ref<SourceFilter>(loadSourceFilter(browserStorage()));
const noSourceSelected = ref(false);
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
      sourceMatchesKeyword(item.source_id, q) ||
      item.related_symbols.some((sym) => sym.toLowerCase().includes(q))
  );
});

const tierCounts = computed(() => ({
  ALL: listData.value?.total_cached ?? 0,
  T1_OFFICIAL: listData.value?.tier_counts?.T1_OFFICIAL ?? 0,
  T2_MEDIA: listData.value?.tier_counts?.T2_MEDIA ?? 0,
  T3_SOCIAL: listData.value?.tier_counts?.T3_SOCIAL ?? 0,
}));

const sourceOptions = computed(() => {
  const tiers: Record<string, string> = { ...sourceFilter.value.knownSources, ...(listData.value?.source_tiers ?? {}) };
  const ids = new Set<string>([...(listData.value?.available_sources ?? Object.keys(tiers)), ...sourceFilter.value.selected]);
  return sortSourcesByName(ids).map((id) => ({ id, name: sourceDisplayName(id), tier: tierShortLabel(tiers[id]) }));
});

// REQ-FH-041: the Sources control is one dropdown; Escape or a click outside closes it.
const sourceMenuOpen = ref(false);
const sourceMenuRef = ref<HTMLElement | null>(null);
const sourceSummary = computed(() => sourceFilterSummary(sourceFilter.value));

function toggleSourceMenu() {
  sourceMenuOpen.value = !sourceMenuOpen.value;
}

function onDocumentPointerDown(event: PointerEvent) {
  if (!sourceMenuOpen.value) return;
  const root = sourceMenuRef.value;
  if (root && event.target instanceof Node && !root.contains(event.target)) {
    sourceMenuOpen.value = false;
  }
}

function onDocumentKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && sourceMenuOpen.value) {
    sourceMenuOpen.value = false;
  }
}

function updateSourceFilter(next: SourceFilter) {
  sourceFilter.value = next;
  saveSourceFilter(browserStorage(), next);
  void loadNews();
}

function setSourceMode(mode: SourceMode) {
  if (mode === sourceFilter.value.mode) return;
  updateSourceFilter({ ...sourceFilter.value, mode });
}

function handleSourceToggle(id: string) {
  updateSourceFilter({ ...sourceFilter.value, selected: toggleSource(sourceFilter.value.selected, id) });
}

async function loadNews() {
  controller?.abort();
  controller = new AbortController();
  const seq = ++reqSeq;
  errorMsg.value = null;
  const query = sourceQuery(sourceFilter.value);
  noSourceSelected.value = query === null;
  if (query === null) {
    // Only selected with nothing checked: no request.
    loading.value = false;
    return;
  }
  loading.value = true;

  try {
    const resp = await fetchIntelligence(
      {
        tier: selectedTier.value === "ALL" ? null : selectedTier.value,
        sourceIds: query.sourceIds,
        excludeSourceIds: query.excludeSourceIds,
        limit: 100,
      },
      props.apiToken,
      controller.signal
    );
    if (seq !== reqSeq) return;
    listData.value = resp;
    emit("update-count", resp.total_cached);
    if (resp.source_tiers) {
      sourceFilter.value = { ...sourceFilter.value, knownSources: { ...resp.source_tiers } };
      saveSourceFilter(browserStorage(), sourceFilter.value);
    }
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

watch(
  () => props.apiToken,
  () => {
    void loadNews();
  }
);

onMounted(() => {
  document.addEventListener("pointerdown", onDocumentPointerDown);
  document.addEventListener("keydown", onDocumentKeydown);
  void loadNews();
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onDocumentPointerDown);
  document.removeEventListener("keydown", onDocumentKeydown);
});
</script>

<template>
  <section class="dashboard-section">
    <div class="hero-card">
      <div>
        <h2>Global Financial News Hub</h2>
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
        <input
          v-model="keyword"
          type="search"
          class="text-input"
          placeholder="Search titles, summaries or symbols..."
          aria-label="Keyword search"
        />
        <div ref="sourceMenuRef" class="source-dropdown">
          <button
            type="button"
            class="btn-secondary source-dropdown-toggle"
            aria-haspopup="true"
            :aria-expanded="sourceMenuOpen"
            aria-controls="source-dropdown-panel"
            @click="toggleSourceMenu"
          >
            Sources: {{ sourceSummary }} <span aria-hidden="true">▾</span>
          </button>
          <div v-if="sourceMenuOpen" id="source-dropdown-panel" class="source-dropdown-panel" role="group" aria-label="Source filter">
            <div class="source-modes" role="group" aria-label="Source filter mode">
              <button
                v-for="opt in SOURCE_MODE_OPTIONS"
                :key="opt.value"
                type="button"
                class="chip"
                :class="{ active: sourceFilter.mode === opt.value }"
                :aria-pressed="sourceFilter.mode === opt.value"
                @click="setSourceMode(opt.value)"
              >
                {{ opt.label }}
              </button>
            </div>
            <div v-if="sourceFilter.mode !== 'all'" class="source-checks">
              <label v-for="src in sourceOptions" :key="src.id" class="source-check" :title="src.id">
                <input
                  type="checkbox"
                  :checked="sourceFilter.selected.includes(src.id)"
                  :disabled="!sourceFilter.selected.includes(src.id) && sourceFilter.selected.length >= MAX_SOURCE_FILTER_VALUES"
                  @change="handleSourceToggle(src.id)"
                />
                <span>{{ src.name }}</span>
                <span v-if="src.tier" class="source-tier">{{ src.tier }}</span>
              </label>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Intelligence feed</h3>
        <span class="muted">Showing {{ noSourceSelected ? 0 : filteredItems.length }} items</span>
      </div>

      <p v-if="noSourceSelected" class="muted">{{ NO_SOURCE_SELECTED_TEXT }}</p>
      <div v-else-if="loading" class="loading-box" aria-live="polite" aria-busy="true">
        Loading news...
      </div>

      <NewsFeedList
        v-else
        :items="filteredItems"
        :show-symbols="true"
        empty-text="No news matches these filters; try Refresh now."
        @open-symbol="(sym) => emit('open-symbol', sym)"
      />
    </div>
  </section>
</template>
