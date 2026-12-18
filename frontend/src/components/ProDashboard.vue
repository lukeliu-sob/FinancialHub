<script setup lang="ts">
import { computed, ref } from "vue";
import type { ProMarketView } from "../types/api";
import {
  DURATION_KEYS,
  dateTickIndices,
  defaultDuration,
  nearestIndex,
  niceTicks,
  scaleLinear,
  tickDecimals,
  type DurationKey,
} from "../utils/chartScale";
import NewsFeedList from "./NewsFeedList.vue";

const props = defineProps<{
  view: ProMarketView;
  duration: DurationKey | null;
  isWatched: boolean;
  refreshingNews: boolean;
}>();

const emit = defineEmits<{
  (e: "toggle-watch", symbol: string): void;
  (e: "select-duration", key: DurationKey): void;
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

// REQ-FH-033: selected duration; null means the server default for this instrument.
const selectedDuration = computed<DurationKey>(() => props.duration ?? defaultDuration(props.view.asset_class));

// REQ-FH-033 (superseding REQ-FH-031): price chart geometry (viewBox units). The price axis sits on the right.
const CHART = { width: 640, height: 240, left: 8, right: 568, top: 12, bottom: 204 } as const;
const PLOT_W = CHART.right - CHART.left;

const chart = computed(() => {
  const bars = props.view.bars;
  if (bars.length === 0) return null;
  const closes = bars.map((b) => b.adjusted_close);
  const dates = bars.map((b) => b.bar_timestamp.slice(0, 10));
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const ticks = niceTicks(min, max);
  const lo = ticks[0];
  const hi = ticks[ticks.length - 1];
  const decimals = tickDecimals(ticks);
  const x = (i: number) => (bars.length === 1 ? CHART.left + PLOT_W / 2 : CHART.left + (i / (bars.length - 1)) * PLOT_W);
  const y = (v: number) => scaleLinear(v, lo, hi, CHART.bottom, CHART.top);
  const points = closes.map((c, i) => `${x(i).toFixed(1)},${y(c).toFixed(1)}`).join(" ");
  const last = closes.length - 1;
  return {
    closes,
    dates,
    min,
    max,
    points,
    x,
    y,
    priceTicks: ticks.map((t) => ({ value: t, y: y(t), label: t.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals }) })),
    dateTicks: dateTickIndices(bars.length).map((i) => ({ index: i, x: x(i), label: dates[i] })),
    latest: { x: x(last), y: y(closes[last]), value: closes[last] },
    summary: `${props.view.symbol} adjusted close from ${dates[0]} to ${dates[last]}: low ${min.toFixed(2)}, high ${max.toFixed(2)}, latest ${closes[last].toFixed(2)}`,
  };
});

const activeIndex = ref<number | null>(null);

const tooltip = computed(() => {
  const c = chart.value;
  const i = activeIndex.value;
  if (!c || i === null || i >= c.closes.length) return null;
  const px = c.x(i);
  const boxW = 150;
  return {
    x: px,
    y: c.y(c.closes[i]),
    boxX: Math.min(Math.max(px - boxW / 2, CHART.left), CHART.right - boxW),
    boxW,
    date: c.dates[i],
    value: c.closes[i].toFixed(2),
  };
});

function handlePointer(event: MouseEvent) {
  const c = chart.value;
  const svg = event.currentTarget as SVGSVGElement | null;
  if (!c || !svg) return;
  const rect = svg.getBoundingClientRect();
  if (rect.width === 0) return;
  const vx = ((event.clientX - rect.left) / rect.width) * CHART.width - CHART.left;
  activeIndex.value = nearestIndex(vx, PLOT_W, c.closes.length);
}

function handleKey(event: KeyboardEvent) {
  const c = chart.value;
  if (!c) return;
  const lastIdx = c.closes.length - 1;
  const current = activeIndex.value ?? lastIdx;
  if (event.key === "ArrowLeft") activeIndex.value = Math.max(0, current - 1);
  else if (event.key === "ArrowRight") activeIndex.value = Math.min(lastIdx, current + 1);
  else if (event.key === "Home") activeIndex.value = 0;
  else if (event.key === "End") activeIndex.value = lastIdx;
  else return;
  event.preventDefault();
}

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

    <div class="panel">
      <div class="panel-header">
        <h3>Adjusted Close Trajectory</h3>
        <span v-if="chart" class="muted">{{ chart.dates[0] }} – {{ chart.dates[chart.dates.length - 1] }} (UTC)</span>
      </div>
      <div class="duration-bar" role="group" aria-label="Chart duration">
        <button
          v-for="key in DURATION_KEYS"
          :key="key"
          type="button"
          class="chip"
          :class="{ active: selectedDuration === key }"
          :aria-pressed="selectedDuration === key"
          @click="emit('select-duration', key)"
        >
          {{ key }}
        </button>
      </div>
      <p v-if="!chart" class="muted empty-state">No price data for this period.</p>
      <svg
        v-else
        :viewBox="`0 0 ${CHART.width} ${CHART.height}`"
        class="price-chart"
        role="img"
        tabindex="0"
        :aria-label="chart.summary"
        @mousemove="handlePointer"
        @mouseleave="activeIndex = null"
        @focus="activeIndex = activeIndex ?? chart.closes.length - 1"
        @blur="activeIndex = null"
        @keydown="handleKey"
      >
        <g class="chart-axis chart-axis-price">
          <g v-for="tick in chart.priceTicks" :key="`p-${tick.value}`">
            <line class="chart-grid" :x1="CHART.left" :x2="CHART.right" :y1="tick.y" :y2="tick.y" />
            <text class="chart-label" :x="CHART.right + 6" :y="tick.y + 4">{{ tick.label }}</text>
          </g>
        </g>
        <g class="chart-axis chart-axis-time">
          <g v-for="(tick, i) in chart.dateTicks" :key="`d-${tick.index}`">
            <line class="chart-tick" :x1="tick.x" :x2="tick.x" :y1="CHART.bottom" :y2="CHART.bottom + 4" />
            <text
              class="chart-label"
              :x="tick.x"
              :y="CHART.bottom + 18"
              :text-anchor="i === 0 ? 'start' : i === chart.dateTicks.length - 1 ? 'end' : 'middle'"
            >
              {{ tick.label }}
            </text>
          </g>
        </g>
        <polyline class="chart-line" fill="none" :points="chart.points" />
        <g class="chart-latest">
          <circle :cx="chart.latest.x" :cy="chart.latest.y" r="4" />
          <text class="chart-latest-label" :x="chart.latest.x - 6" :y="chart.latest.y - 8" text-anchor="end">
            {{ chart.latest.value.toFixed(2) }}
          </text>
        </g>
        <g v-if="tooltip" class="chart-tooltip" pointer-events="none">
          <line class="chart-crosshair" :x1="tooltip.x" :x2="tooltip.x" :y1="CHART.top" :y2="CHART.bottom" />
          <circle :cx="tooltip.x" :cy="tooltip.y" r="4.5" />
          <rect :x="tooltip.boxX" :y="CHART.top" :width="tooltip.boxW" height="22" rx="4" />
          <text :x="tooltip.boxX + tooltip.boxW / 2" :y="CHART.top + 15" text-anchor="middle">
            {{ tooltip.date }} · {{ tooltip.value }}
          </text>
        </g>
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
      <NewsFeedList
        :items="view.intelligence_feed"
        :show-snippet="false"
        :empty-text="`No news for ${view.symbol} yet; click Fetch news for this symbol.`"
      />
    </div>
  </section>
</template>
