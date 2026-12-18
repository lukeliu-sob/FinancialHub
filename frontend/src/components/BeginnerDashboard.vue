<script setup lang="ts">
import { computed } from "vue";
import { safeHref } from "../services/apiClient";
import type { AnalysisResponse, BeginnerMarketView } from "../types/api";
import CredibilityBadge from "./CredibilityBadge.vue";

const props = defineProps<{
  view: BeginnerMarketView;
  analysis: AnalysisResponse | null;
  analysisError: string | null;
  analyzing: boolean;
  isWatched: boolean;
  refreshingNews: boolean;
}>();

const emit = defineEmits<{
  (e: "run-analysis"): void;
  (e: "toggle-watch", symbol: string): void;
  (e: "refresh-symbol-news", symbol: string): void;
  (e: "open-news-hub"): void;
}>();

const REASON_LABELS: Record<string, string> = {
  llm_disabled: "Local AI assistant is disabled (safe fallback)",
  llm_unreachable: "Local AI service is unreachable",
  llm_timeout: "Local AI service timed out",
  schema_validation_failed: "AI output failed structured safety validation",
  numeric_grounding_failed: "AI output was blocked to prevent fabricated financial figures",
  tool_whitelist_violation: "AI requested an unauthorized action and was blocked",
};

// REQ-FH-027: INDEX and FUTURE views show market-level cards instead of company cards.
const ASSET_CLASS_LABELS: Record<string, string> = {
  EQUITY: "Stock",
  ETF: "ETF",
  FUND: "Fund",
  INDEX: "Index",
  COMMODITY: "Commodity",
  FUTURE: "Futures (main continuous)",
  FX: "Currency",
  OTHER: "Other",
};

const STATUS_LABELS: Record<string, string> = {
  healthy: "Healthy",
  watch: "Watch",
  caution: "Caution",
  neutral: "Neutral",
};

const groundedFactEntries = computed(() => {
  const facts = props.analysis?.grounded_facts ?? {};
  return Object.entries(facts).filter(([, val]) => val !== null && val !== undefined);
});

function formatReason(reason?: string): string {
  if (!reason) return "Safe fallback mode";
  return REASON_LABELS[reason] ?? "Safe fallback mode";
}
</script>

<template>
  <section class="dashboard-section">
    <div class="hero-card">
      <div>
        <div class="hero-title-row">
          <span class="mode-pill">Beginner View</span>
          <span v-if="view.asset_class" class="asset-class-pill">{{ ASSET_CLASS_LABELS[view.asset_class] ?? view.asset_class }}</span>
          <button
            type="button"
            class="watch-btn"
            :class="{ active: isWatched }"
            @click="emit('toggle-watch', view.symbol)"
          >
            {{ isWatched ? "★ Watching" : "☆ Add to Watchlist" }}
          </button>
        </div>
        <h2>{{ view.symbol }}</h2>
        <p class="plain-summary">{{ view.plain_summary }}</p>
      </div>
      <div class="price-box" v-if="view.latest_price !== null">
        <div class="price-value">{{ view.latest_price.toFixed(2) }}</div>
        <div
          v-if="view.price_change_pct !== null"
          class="price-delta"
          :class="view.price_change_pct >= 0 ? 'up' : 'down'"
        >
          {{ view.price_change_pct >= 0 ? "+" : "" }}{{ view.price_change_pct.toFixed(2) }}%
        </div>
      </div>
    </div>

    <div class="cards-grid">
      <article v-for="card in view.health_cards" :key="card.key" class="health-card" :class="`status-${card.status}`">
        <div class="card-head">
          <h3>{{ card.title }}</h3>
          <span class="status-tag">{{ STATUS_LABELS[card.status] ?? card.status }}</span>
        </div>
        <div class="card-metric">{{ card.value_display }}</div>
        <p class="card-note">{{ card.explanation }}</p>
      </article>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Guarded AI Narrative</h3>
        <button type="button" class="btn-secondary" :disabled="analyzing" @click="emit('run-analysis')">
          {{ analyzing ? "Analyzing..." : "Run analysis" }}
        </button>
      </div>

      <div v-if="analysisError" class="error-banner" role="alert">
        {{ analysisError }}
      </div>

      <div v-else-if="analysis" class="analysis-box">
        <div v-if="analysis.status === 'fail_closed'" class="fail-closed-banner">
          <strong>{{ formatReason(analysis.reason) }}</strong>
          <p>{{ analysis.message }}</p>
          <dl v-if="groundedFactEntries.length" class="facts-list">
            <div v-for="[k, v] in groundedFactEntries" :key="k" class="fact-row">
              <dt>{{ k }}</dt>
              <dd>{{ v }}</dd>
            </div>
          </dl>
        </div>
        <div v-else>
          <p class="analysis-summary">{{ analysis.summary }}</p>
          <ul v-if="analysis.key_points?.length" class="key-points">
            <li v-for="(pt, idx) in analysis.key_points" :key="idx">{{ pt }}</li>
          </ul>
        </div>
        <p class="analysis-meta">
          <span v-if="analysis.disclaimer">{{ analysis.disclaimer }}</span>
          <span v-if="analysis.data_timestamp_utc"> · Data UTC: {{ analysis.data_timestamp_utc }}</span>
        </p>
      </div>
      <p v-else class="muted">
        Click "Run analysis" for a guarded narrative based on real market data and news. When the local LLM is disabled, the system safely returns deterministic indicator facts.
      </p>
    </div>

    <div class="panel">
      <div class="panel-header">
        <div>
          <h3>Related intelligence ({{ view.intelligence_feed.length }} items)</h3>
        </div>
        <div class="panel-actions">
          <button
            type="button"
            class="btn-secondary btn-sm"
            :disabled="refreshingNews"
            @click="emit('refresh-symbol-news', view.symbol)"
          >
            {{ refreshingNews ? "Fetching..." : "Fetch news for this symbol" }}
          </button>
          <button type="button" class="link-btn" @click="emit('open-news-hub')">View all market news →</button>
        </div>
      </div>

      <div v-if="view.intelligence_feed.length === 0" class="muted">
        No cached news linked to {{ view.symbol }} yet. Click "Fetch news for this symbol" to pull it now, or open the News Hub for market-wide intelligence.
      </div>
      <ul v-else class="intel-list">
        <li v-for="(item, idx) in view.intelligence_feed" :key="`${item.source_id}-${idx}`" class="intel-item">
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
        </li>
      </ul>
    </div>
  </section>
</template>
