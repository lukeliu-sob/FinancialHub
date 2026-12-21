<script setup lang="ts">
// Shared paginated news list (REQ-FH-029). Pages the items it is given; never calls the API.
import { computed, ref, watch } from "vue";
import { safeHref } from "../services/apiClient";
import { sourceDisplayName } from "../utils/newsSources";
import type { IntelligenceCard } from "../types/api";
import {
  PAGE_SIZE_DEFAULT,
  PAGE_SIZE_MAX,
  PAGE_SIZE_MIN,
  PAGE_SIZE_STORAGE_KEY,
  clampPage,
  clampPageSize,
  pageCount,
  pageSlice,
} from "../utils/pagination";
import CredibilityBadge from "./CredibilityBadge.vue";

const props = withDefaults(
  defineProps<{
    items: IntelligenceCard[];
    emptyText: string;
    showSymbols?: boolean;
    showSnippet?: boolean;
  }>(),
  { showSymbols: false, showSnippet: true }
);

const emit = defineEmits<{
  (e: "open-symbol", symbol: string): void;
}>();

const PAGE_SIZE_OPTIONS = Array.from({ length: PAGE_SIZE_MAX - PAGE_SIZE_MIN + 1 }, (_, i) => PAGE_SIZE_MIN + i);

function readStoredPageSize(): number {
  try {
    return clampPageSize(window.localStorage.getItem(PAGE_SIZE_STORAGE_KEY) ?? PAGE_SIZE_DEFAULT);
  } catch {
    return PAGE_SIZE_DEFAULT;
  }
}

const pageSize = ref(readStoredPageSize());
const page = ref(1);

const totalPages = computed(() => pageCount(props.items.length, pageSize.value));
const currentPage = computed(() => clampPage(page.value, props.items.length, pageSize.value));
const visibleItems = computed(() => pageSlice(props.items, currentPage.value, pageSize.value));

// A new list (refresh, filter or keyword change) starts again on page 1.
watch(
  () => props.items,
  () => {
    page.value = 1;
  }
);

watch(pageSize, (size) => {
  page.value = 1;
  try {
    window.localStorage.setItem(PAGE_SIZE_STORAGE_KEY, String(clampPageSize(size)));
  } catch {
    // Storage unavailable (private mode): keep the choice for this session only.
  }
});

function go(delta: number) {
  page.value = clampPage(currentPage.value + delta, props.items.length, pageSize.value);
}
</script>

<template>
  <div class="news-feed">
    <p v-if="items.length === 0" class="muted empty-state">{{ emptyText }}</p>
    <template v-else>
      <ul class="intel-list">
        <li
          v-for="(item, idx) in visibleItems"
          :key="`${item.source_id}-${item.published_at}-${idx}`"
          class="intel-item"
        >
          <div class="intel-top">
            <CredibilityBadge :badge="item.credibility_badge" />
            <span class="source-pill" :title="item.source_id">{{ sourceDisplayName(item.source_id) }}</span>
            <span class="intel-meta">UTC: {{ item.published_at }}</span>
          </div>
          <h4>
            <a v-if="safeHref(item.url)" :href="safeHref(item.url)!" target="_blank" rel="noopener noreferrer">
              {{ item.title }}
            </a>
            <span v-else>{{ item.title }}</span>
          </h4>
          <p v-if="showSnippet && item.snippet" class="intel-snippet">{{ item.snippet }}</p>
          <div v-if="showSymbols && item.related_symbols.length" class="symbol-tags">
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

      <nav class="pager" aria-label="News pages">
        <button type="button" class="btn-secondary btn-sm" :disabled="currentPage <= 1" @click="go(-1)">
          ← Previous
        </button>
        <span class="pager-status" aria-live="polite">Page {{ currentPage }} of {{ totalPages }}</span>
        <button type="button" class="btn-secondary btn-sm" :disabled="currentPage >= totalPages" @click="go(1)">
          Next →
        </button>
        <label class="pager-size">
          Per page
          <select v-model.number="pageSize" class="select-input">
            <option v-for="n in PAGE_SIZE_OPTIONS" :key="n" :value="n">{{ n }}</option>
          </select>
        </label>
      </nav>
    </template>
  </div>
</template>
