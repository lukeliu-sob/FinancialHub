<script setup lang="ts">
// REQ-FH-035: Search page with filters and pages of 20 (REQ-FH-034 API). Requests only on
// submit, filter change or page change; never per keystroke.
import { computed, ref, watch } from "vue";
import { ApiError, searchInstruments } from "../services/apiClient";
import type { AssetClass, InstrumentRecordDTO } from "../types/api";
import { SEARCH_PAGE_SIZE, searchOffset, searchPageCount } from "../utils/search";

const props = defineProps<{
  request: { query: string; nonce: number };
  watchlist: string[];
  apiToken: string;
}>();

const emit = defineEmits<{
  (e: "open-symbol", symbol: string): void;
  (e: "add-symbol", symbol: string): void;
  (e: "auth-required"): void;
}>();

const ASSET_CLASS_FILTERS: { value: AssetClass | null; label: string }[] = [
  { value: null, label: "All types" },
  { value: "EQUITY", label: "Stock" },
  { value: "ETF", label: "ETF" },
  { value: "FUND", label: "Fund" },
  { value: "INDEX", label: "Index" },
  { value: "FUTURE", label: "Futures" },
  { value: "OTHER", label: "Other" },
];
const EXCHANGE_FILTERS: (string | null)[] = [null, "NASDAQ", "HKEX", "SSE", "SZSE", "INDX", "CME"];
const ASSET_CLASS_LABELS: Record<string, string> = {
  EQUITY: "Stock",
  ETF: "ETF",
  FUND: "Fund",
  INDEX: "Index",
  COMMODITY: "Commodity",
  FUTURE: "Futures",
  FX: "Currency",
  OTHER: "Other",
};

const draft = ref(props.request.query);
const submitted = ref(props.request.query);
const assetClass = ref<AssetClass | null>(null);
const exchange = ref<string | null>(null);
const page = ref(1);
const results = ref<InstrumentRecordDTO[]>([]);
const total = ref(0);
const loading = ref(false);
const errorMsg = ref<string | null>(null);
const totalPages = computed(() => searchPageCount(total.value));

let controller: AbortController | null = null;

async function load() {
  const q = submitted.value.trim();
  if (!q) {
    results.value = [];
    total.value = 0;
    return;
  }
  controller?.abort();
  controller = new AbortController();
  loading.value = true;
  errorMsg.value = null;
  try {
    const resp = await searchInstruments(q, props.apiToken, controller.signal, {
      assetClass: assetClass.value,
      listingExchange: exchange.value,
      offset: searchOffset(page.value),
    });
    results.value = resp.results;
    total.value = resp.total;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    if (err instanceof ApiError && err.status === 401) emit("auth-required");
    results.value = [];
    total.value = 0;
    errorMsg.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

function submit() {
  submitted.value = draft.value.trim();
  page.value = 1;
  void load();
}

function setAssetClass(value: AssetClass | null) {
  if (assetClass.value === value) return;
  assetClass.value = value;
  page.value = 1;
  void load();
}

function setExchange(value: string | null) {
  if (exchange.value === value) return;
  exchange.value = value;
  page.value = 1;
  void load();
}

function goPage(delta: number) {
  const next = Math.min(totalPages.value, Math.max(1, page.value + delta));
  if (next === page.value) return;
  page.value = next;
  void load();
}

// A new topbar search (even for the same text) runs again.
watch(
  () => props.request.nonce,
  () => {
    draft.value = props.request.query;
    submit();
  },
  { immediate: true }
);
</script>

<template>
  <section class="dashboard-section">
    <form class="panel search-form" role="search" @submit.prevent="submit">
      <label for="search-page-input" class="visually-hidden">Search products</label>
      <input
        id="search-page-input"
        v-model="draft"
        type="search"
        class="text-input"
        maxlength="32"
        autocomplete="off"
        spellcheck="false"
        placeholder="Name or code, e.g. bank, 0700, nasdaq"
      />
      <button type="submit" class="btn-primary">Search</button>
    </form>

    <div class="panel filter-panel">
      <div class="tier-tabs" role="group" aria-label="Filter by type">
        <button
          v-for="f in ASSET_CLASS_FILTERS"
          :key="f.label"
          type="button"
          class="chip"
          :class="{ active: assetClass === f.value }"
          :aria-pressed="assetClass === f.value"
          @click="setAssetClass(f.value)"
        >
          {{ f.label }}
        </button>
      </div>
      <div class="tier-tabs" role="group" aria-label="Filter by exchange">
        <button
          v-for="ex in EXCHANGE_FILTERS"
          :key="ex ?? 'all'"
          type="button"
          class="chip"
          :class="{ active: exchange === ex }"
          :aria-pressed="exchange === ex"
          @click="setExchange(ex)"
        >
          {{ ex ?? "All exchanges" }}
        </button>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Results</h3>
        <span v-if="submitted" class="muted" aria-live="polite">{{ total }} matches for "{{ submitted }}"</span>
      </div>

      <p v-if="errorMsg" class="watchlist-error" role="alert">{{ errorMsg }}</p>
      <div v-else-if="loading" class="loading-box" aria-busy="true">Searching...</div>
      <p v-else-if="!submitted" class="muted empty-state">Type a name or code and press Search.</p>
      <p v-else-if="results.length === 0" class="muted empty-state">No products match; try fewer words or another filter.</p>
      <template v-else>
        <div class="table-wrap">
          <table class="data-table search-results">
            <thead>
              <tr>
                <th>Code</th>
                <th>Name</th>
                <th>Type</th>
                <th>Exchange</th>
                <th>Currency</th>
                <th><span class="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in results" :key="item.symbol">
                <td>
                  <button type="button" class="symbol-link" @click="emit('open-symbol', item.symbol)">{{ item.symbol }}</button>
                </td>
                <td>{{ item.name_en }}</td>
                <td>{{ ASSET_CLASS_LABELS[item.asset_class] ?? item.asset_class }}</td>
                <td>{{ item.listing_exchange }}</td>
                <td>{{ item.currency ?? "—" }}</td>
                <td class="search-actions">
                  <button type="button" class="btn-secondary btn-sm" @click="emit('open-symbol', item.symbol)">Open</button>
                  <button
                    type="button"
                    class="btn-secondary btn-sm"
                    :disabled="watchlist.includes(item.symbol)"
                    @click="emit('add-symbol', item.symbol)"
                  >
                    {{ watchlist.includes(item.symbol) ? "★ Watching" : "☆ Add to Watchlist" }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <nav class="pager" aria-label="Search result pages">
          <button type="button" class="btn-secondary btn-sm" :disabled="page <= 1" @click="goPage(-1)">← Previous</button>
          <span class="pager-status">Page {{ page }} of {{ totalPages }}</span>
          <button type="button" class="btn-secondary btn-sm" :disabled="page >= totalPages" @click="goPage(1)">Next →</button>
          <span class="muted pager-size">{{ SEARCH_PAGE_SIZE }} per page</span>
        </nav>
      </template>
    </div>
  </section>
</template>
