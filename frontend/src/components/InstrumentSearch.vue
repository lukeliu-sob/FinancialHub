<script setup lang="ts">
// REQ-FH-034/035: search box backed by the local Instrument Catalog (ARIA combobox pattern).
// With showSearchButton, Enter or the Search button opens the Search page unless a suggestion
// was chosen with the arrow keys or a complete Canonical Symbol was typed.
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ApiError, searchInstruments } from "../services/apiClient";
import type { InstrumentRecordDTO } from "../types/api";
import { CANONICAL_RE, searchBoxAction } from "../utils/search";

const props = withDefaults(
  defineProps<{
    apiToken: string;
    watchlist: string[];
    label?: string;
    placeholder?: string;
    idPrefix?: string;
    showSearchButton?: boolean;
  }>(),
  {
    showSearchButton: false,
    label: "Search products",
    placeholder: "Name or code, e.g. apple, NVDA",
    idPrefix: "instrument-search",
  }
);

const emit = defineEmits<{
  (e: "open-symbol", symbol: string): void;
  (e: "add-symbol", symbol: string): void;
  (e: "auth-required"): void;
  (e: "search", query: string): void;
}>();

const PRINTABLE_ASCII_RE = /^[\x20-\x7E]{1,32}$/;

const query = ref("");
const results = ref<InstrumentRecordDTO[]>([]);
const expanded = ref(false);
const activeIndex = ref(-1);
const loading = ref(false);
const errorMsg = ref<string | null>(null);
// True once the user moves through suggestions with the arrow keys (REQ-FH-035).
const navigated = ref(false);

let debounceTimer: number | undefined;
let controller: AbortController | null = null;

const inputId = computed(() => `${props.idPrefix}-input`);
const listboxId = computed(() => `${props.idPrefix}-listbox`);
const statusId = computed(() => `${props.idPrefix}-status`);
const activeOptionId = computed(() =>
  activeIndex.value >= 0 ? `${props.idPrefix}-option-${activeIndex.value}` : undefined
);
const typedCanonical = computed(() => {
  const upper = query.value.trim().toUpperCase();
  return CANONICAL_RE.test(upper) ? upper : null;
});
const statusText = computed(() => {
  if (!query.value.trim()) return "";
  if (errorMsg.value) return errorMsg.value;
  if (loading.value) return "";
  return results.value.length === 1 ? "1 result" : `${results.value.length} results`;
});

async function runSearch(text: string) {
  controller?.abort();
  controller = new AbortController();
  loading.value = true;
  errorMsg.value = null;
  try {
    const resp = await searchInstruments(text, props.apiToken, controller.signal);
    if (text !== query.value.trim()) return;
    results.value = resp.results;
    // The Search-page box highlights nothing until the user navigates, so Enter means "show all results".
    activeIndex.value = resp.results.length && !props.showSearchButton ? 0 : -1;
    navigated.value = false;
    expanded.value = true;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    if (err instanceof ApiError && err.status === 401) emit("auth-required");
    results.value = [];
    activeIndex.value = -1;
    errorMsg.value = err instanceof Error ? err.message : String(err);
    expanded.value = true;
  } finally {
    loading.value = false;
  }
}

watch(query, (value) => {
  window.clearTimeout(debounceTimer);
  navigated.value = false;
  const text = value.trim();
  if (!text) {
    controller?.abort();
    results.value = [];
    expanded.value = false;
    activeIndex.value = -1;
    errorMsg.value = null;
    return;
  }
  if (!PRINTABLE_ASCII_RE.test(text)) {
    results.value = [];
    activeIndex.value = -1;
    errorMsg.value = "Use English letters, digits or symbols (up to 32 characters).";
    expanded.value = true;
    return;
  }
  debounceTimer = window.setTimeout(() => void runSearch(text), 200);
});

function close() {
  expanded.value = false;
  activeIndex.value = -1;
}

function choose(symbol: string) {
  emit("open-symbol", symbol);
  query.value = "";
  close();
}

function submitSearch(trigger: "enter" | "button") {
  const current = activeIndex.value >= 0 ? results.value[activeIndex.value] : undefined;
  const action = searchBoxAction({
    trigger,
    query: query.value,
    navigatedSymbol: navigated.value && expanded.value && current ? current.symbol : null,
  });
  if (action.kind === "open") {
    choose(action.symbol);
  } else if (action.kind === "search") {
    emit("search", action.query);
    query.value = "";
    close();
  }
}

function onKeydown(event: KeyboardEvent) {
  if ((event.key === "ArrowDown" || event.key === "ArrowUp") && results.value.length) {
    navigated.value = true;
  }
  if (event.key === "Enter" && props.showSearchButton) {
    event.preventDefault();
    submitSearch("enter");
    return;
  }
  if (event.key === "ArrowDown") {
    event.preventDefault();
    if (!expanded.value && results.value.length) expanded.value = true;
    if (results.value.length) activeIndex.value = (activeIndex.value + 1) % results.value.length;
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    if (results.value.length) {
      activeIndex.value = activeIndex.value <= 0 ? results.value.length - 1 : activeIndex.value - 1;
    }
  } else if (event.key === "Enter") {
    event.preventDefault();
    if (expanded.value && activeIndex.value >= 0 && results.value[activeIndex.value]) {
      choose(results.value[activeIndex.value].symbol);
    } else if (typedCanonical.value) {
      // Exchange-qualified codes outside the catalog (e.g. 0700.HK) can still be opened directly.
      choose(typedCanonical.value);
    }
  } else if (event.key === "Escape") {
    if (expanded.value) {
      event.preventDefault();
      close();
    } else {
      query.value = "";
    }
  }
}

function onBlur() {
  window.setTimeout(close, 120);
}

onBeforeUnmount(() => {
  window.clearTimeout(debounceTimer);
  controller?.abort();
});
</script>

<template>
  <div class="instrument-search">
    <label :for="inputId" class="visually-hidden">{{ label }}</label>
    <input
      :id="inputId"
      v-model="query"
      class="instrument-search-input"
      type="search"
      role="combobox"
      autocomplete="off"
      spellcheck="false"
      maxlength="32"
      :placeholder="placeholder"
      :aria-expanded="expanded"
      :aria-controls="listboxId"
      aria-autocomplete="list"
      :aria-activedescendant="activeOptionId"
      :aria-describedby="statusId"
      @keydown="onKeydown"
      @focus="expanded = results.length > 0 || !!errorMsg"
      @blur="onBlur"
    />
    <button
      v-if="showSearchButton"
      type="button"
      class="btn-secondary btn-sm instrument-search-btn"
      @mousedown.prevent
      @click="submitSearch('button')"
    >
      Search
    </button>
    <span :id="statusId" class="visually-hidden" aria-live="polite">{{ statusText }}</span>

    <ul v-show="expanded" :id="listboxId" class="instrument-search-list" role="listbox" :aria-label="label">
      <li v-if="errorMsg" class="instrument-search-empty" role="presentation">{{ errorMsg }}</li>
      <li v-else-if="!loading && results.length === 0" class="instrument-search-empty" role="presentation">
        No catalog match.
        <template v-if="typedCanonical">Press Enter to open {{ typedCanonical }}.</template>
      </li>
      <li
        v-for="(item, idx) in results"
        :id="`${idPrefix}-option-${idx}`"
        :key="item.symbol"
        role="option"
        class="instrument-search-option"
        :class="{ active: idx === activeIndex }"
        :aria-selected="idx === activeIndex"
        @mousedown.prevent
        @mouseenter="activeIndex = idx"
        @click="choose(item.symbol)"
      >
        <span class="instrument-code">{{ item.symbol }}</span>
        <span class="instrument-name">{{ item.name_en }}</span>
        <span class="instrument-meta">{{ item.asset_class }} · {{ item.listing_exchange }}</span>
        <button
          type="button"
          class="instrument-watch-btn"
          tabindex="-1"
          :aria-label="watchlist.includes(item.symbol) ? `${item.symbol} is on your Watchlist` : `Add ${item.symbol} to Watchlist`"
          :disabled="watchlist.includes(item.symbol)"
          @mousedown.prevent
          @click.stop="emit('add-symbol', item.symbol)"
        >
          {{ watchlist.includes(item.symbol) ? "★ Watching" : "☆ Add" }}
        </button>
      </li>
    </ul>
  </div>
</template>
