// Payload behind the Paper Monitor page (GET /api/v1/dashboard/paper).
import type { DownstreamError, PositionDto } from '@/types/overview';

/** paper-execution GET /paper/orders (one row); decimals arrive as strings. */
export interface PaperOrderDto {
  readonly id: number;
  readonly order_id: string;
  readonly intent_id: string | null;
  readonly symbol: string;
  readonly side: string;
  readonly order_type: string;
  readonly quantity: string;
  readonly price: string | null;
  readonly filled_quantity: string;
  readonly avg_fill_price: string | null;
  readonly fee: string;
  readonly slippage_bps: string | null;
  readonly status: string;
  readonly strategy_id: string | null;
  readonly latency_ms: number | null;
  readonly created_at: string | null;
  readonly updated_at: string | null;
}

export interface PaperOrdersPage {
  readonly orders: readonly PaperOrderDto[];
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
}

export interface DashboardPaper {
  readonly timestamp: string;
  readonly environment: string;
  readonly positions: readonly PositionDto[] | DownstreamError;
  readonly orders: PaperOrdersPage | DownstreamError;
}
