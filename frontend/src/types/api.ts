export type UIMode = "beginner" | "pro";

export type CredibilityTier = "T1_OFFICIAL" | "T2_MEDIA" | "T3_SOCIAL";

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

export interface BeginnerMarketView {
  mode: "beginner";
  symbol: string;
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
