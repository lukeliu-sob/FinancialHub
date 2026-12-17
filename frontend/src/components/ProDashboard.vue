<script setup lang="ts">
import { computed } from "vue";
import { safeHref } from "../services/apiClient";
import type { ProMarketView } from "../types/api";
import CredibilityBadge from "./CredibilityBadge.vue";

const props = defineProps<{
  view: ProMarketView;
  isWatched: boolean;
  refreshingNews: boolean;
}>();

const emit = defineEmits<{
  (e: "toggle-watch", symbol: string): void;
  (e: "refresh-symbol-news", symbol: string): void;
  (e: "open-news-hub"): void;
}>();

const latestSma20 = computed(() => {
  const vals = props.view.indicators.sma20.filter((v): v is number => v !== null);
  return vals.length ? vals[vals.length - 1] : null;
});

const latestRsi14 = computed(() => {
  const vals = props.view.indicators.rsi14.filter((v): v is number => v !== null);
  return vals.length ? vals[vals.length - 1] : null;
});

const sparklineStats = computed(() => {
  const closes = props.view.bars.map((b) => b.adjusted_close);
  if (closes.length < 2) return null;
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const last = closes[closes.length - 1];
  const span = max - min || 1;
  const points = closes
    .map((c, idx) => {
      const x = (idx / (closes.length - 1)) * 600;
      const y = 110 - ((c - min) / span) * 90;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  return { points, min, max, last };
});

const recentBars = computed(() => [...props.view.bars].reverse().slice(0, 15));
</script>

<template>
  <section class="dashboard-section">
    <div class="hero-card">
      <div>
        <div class="hero-title-row">
          <span class="mode-pill pro">Pro View</span>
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
        <p class="plain-summary">
          Full OHLCV history, local technical indicators (SMA-20 / RSI-14 / annualized volatility) and tiered intelligence.
        </p>
      </div>
      <div class="price-box" v-if="view.latest_price !== null">
        <div class="price-value">{{ view.latest_price.toFixed(2) }}</div>
        <div class="muted">Latest close</div>
      </div>
    </div>

    <div class="cards-grid">
      <div class="health-card status-neutral">
        <h3>Latest Close</h3>
        <div class="card-metric">{{ view.latest_price !== null ? view.latest_price.toFixed(2) : "—" }}</div>
      </div>
      <div class="health-card status-neutral">
        <h3>SMA-20</h3>
        <div class="card-metric">{{ latestSma20 !== null ? latestSma20.toFixed(2) : "—" }}</div>
      </div>
      <div class="health-card status-neutral">
        <h3>RSI-14</h3>
        <div class="card-metric">{{ latestRsi14 !== null ? latestRsi14.toFixed(2) : "—" }}</div>
      </div>
      <div class="health-card status-neutral">
        <h3>Annualized Volatility</h3>
        <div class="card-metric">
          {{
            view.indicators.annualized_volatility !== null
              ? `${(view.indicators.annualized_volatility * 100).toFixed(1)}%`
              : "—"
          }}
        </div>
      </div>
    </div>

    <div class="panel" v-if="sparklineStats">
      <div class="panel-header">
        <h3>Adjusted Close Trajectory ({{ view.bars.length }} bars)</h3>
        <span class="muted">Min {{ sparklineStats.min.toFixed(2) }} · Max {{ sparklineStats.max.toFixed(2) }}</span>
      </div>
      <svg
        viewBox="0 0 600 120"
        class="sparkline"
        role="img"
        :aria-label="`Adjusted close chart for ${view.symbol}: min ${sparklineStats.min.toFixed(2)}, max ${sparklineStats.max.toFixed(2)}, latest ${sparklineStats.last.toFixed(2)}`"
      >
        <polyline fill="none" stroke="var(--accent)" stroke-width="2.5" :points="sparklineStats.points" />
      </svg>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Recent OHLCV Bars</h3>
        <span class="muted">Showing latest {{ recentBars.length }} of {{ view.bars.length }}</span>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Timestamp (UTC)</th>
              <th>Open</th>
              <th>High</th>
              <th>Low</th>
              <th>Close</th>
              <th>Adj. Close</th>
              <th>Volume</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="bar in recentBars" :key="bar.bar_timestamp">
              <td>{{ bar.bar_timestamp.slice(0, 10) }}</td>
              <td>{{ bar.open.toFixed(2) }}</td>
              <td>{{ bar.high.toFixed(2) }}</td>
              <td>{{ bar.low.toFixed(2) }}</td>
              <td>{{ bar.close.toFixed(2) }}</td>
              <td>{{ bar.adjusted_close.toFixed(2) }}</td>
              <td>{{ bar.volume.toLocaleString() }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">
        <h3>Related intelligence (T1 / T2 / T3)</h3>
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
      <ul v-if="view.intelligence_feed.length" class="intel-list">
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
        </li>
      </ul>
      <p v-else class="muted">
        No cached news linked to {{ view.symbol }} yet. Click "Fetch news for this symbol" to pull it now, or open the News Hub for market-wide intelligence.
      </p>
    </div>
  </section>
</template>
