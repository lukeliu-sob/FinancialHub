export type UIMode = "beginner" | "pro";

export type NavSection = "market" | "news" | "watchlist" | "search";

export type CredibilityTier = "T1_OFFICIAL" | "T2_MEDIA" | "T3_SOCIAL";

export type AssetClass = "EQUITY" | "ETF" | "FUND" | "INDEX" | "COMMODITY" | "FUTURE" | "FX" | "OTHER";

export interface InstrumentRecordDTO {
  symbol: string;
  asset_class: AssetClass;
  listing_exchange: string;
  name_en: string;
  currency: string | null;
  instrument_type: string | null;
  active: boolean;
  last_synced_at: string | null;
}

export interface InstrumentSearchResponse {
  query: string;
  count: number;
  /** Matches after filters (REQ-FH-034). */
  total: number;
  offset: number;
  results: InstrumentRecordDTO[];
}

export interface WatchlistItemDTO {
  symbol: string;
  added_at: string;
  name_en: string | null;
  asset_class: AssetClass | null;
  listing_exchange: string | null;
}

export interface WatchlistResponse {
  count: number;
  max_entries: number;
  items: WatchlistItemDTO[];
}

export interface FocusItemDTO {
  symbol: string;
  score: number;
  matched_terms: string[];
  source_count: number;
  sources: string[];
  duplicate_count: number;
  card: IntelligenceCard;
}

export interface WatchlistFocusResponse {
  window_hours: number;
  threshold: number;
  max_items: number;
  count: number;
  items: FocusItemDTO[];
  data_timestamp_utc: string;
}

export interface HealthResponse {
  status: string;
  llm_enabled: boolean;
  auth_enabled: boolean;
  timestamp_utc: string;
}

export interface CredibilityBadge {
  tier: CredibilityTier;
  code: "T1" | "T2" | "T3";
  label: string;
  tone: "verified" | "standard" | "caution";
}

export interface HealthCard {
  key: string;
  title: string;
  value_display: string;
  status: "healthy" | "watch" | "caution" | "neutral";
  explanation: string;
}

export interface IntelligenceCard {
  source_id: string;
  title: string;
  url: string | null;
  published_at: string;
  category: string;
  credibility_tier: CredibilityTier;
  credibility_badge: CredibilityBadge;
  related_symbols: string[];
  snippet: string;
}

export interface IntelligenceListResponse {
  count: number;
  total_cached: number;
  tier_counts: Record<CredibilityTier, number>;
  available_sources: string[];
  /** Credibility Tier of each available source (REQ-FH-038). */
  source_tiers?: Record<string, CredibilityTier>;
  items: IntelligenceCard[];
  data_timestamp_utc: string;
  disclaimer?: string;
}

export interface CollectorRunReportDTO {
  source_id: string;
  status: string;
  fetched_count: number;
  persisted_count: number;
  error: string | null;
}

export interface IntelligenceRefreshResponse {
  status: string;
  symbol: string | null;
  items_persisted: number;
  duplicates_skipped: number;
  reports: CollectorRunReportDTO[];
  data_timestamp_utc: string;
}

export interface BeginnerMarketView {
  mode: "beginner";
  symbol: string;
  /** Instrument Catalog Asset Class; null when the symbol is not in the catalog (REQ-FH-027). */
  asset_class: AssetClass | null;
  latest_price: number | null;
  price_change_pct: number | null;
  plain_summary: string;
  health_cards: HealthCard[];
  intelligence_feed: IntelligenceCard[];
  disclaimer?: string;
  data_timestamp_utc: string;
}

export interface OHLCVBarDTO {
  symbol: string;
  bar_timestamp: string;
  open: number;
  high: number;
  low: number;
  close: number;
  adjusted_close: number;
  volume: number;
  source: string;
}

export interface ProMarketView {
  mode: "pro";
  symbol: string;
  /** Instrument Catalog Asset Class; picks the chart's default duration (REQ-FH-033). */
  asset_class: AssetClass | null;
  latest_price: number | null;
  bars: OHLCVBarDTO[];
  indicators: {
    sma20: Array<number | null>;
    sma50: Array<number | null>;
    rsi14: Array<number | null>;
    macd: {
      macd: Array<number | null>;
      signal: Array<number | null>;
      histogram: Array<number | null>;
    };
    annualized_volatility: number | null;
    max_drawdown: number | null;
  };
  fundamental: Record<string, unknown> | null;
  intelligence_feed: IntelligenceCard[];
  quant_export_endpoint: string;
  disclaimer?: string;
  data_timestamp_utc: string;
}

export type MarketViewResponse = BeginnerMarketView | ProMarketView;

export interface AnalysisResponse {
  status: "ok" | "fail_closed";
  reason?: string;
  message?: string;
  summary?: string;
  key_points?: string[];
  sentiment?: "bullish" | "neutral" | "bearish" | "mixed";
  grounded_facts: Record<string, unknown>;
  llm_used: boolean;
  model?: string;
  disclaimer?: string;
  data_timestamp_utc?: string;
}
