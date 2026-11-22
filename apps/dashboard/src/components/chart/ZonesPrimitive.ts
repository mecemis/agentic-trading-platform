// Series primitive that paints accumulation/distribution zones as translucent
// horizontal bands spanning the full pane width, under the candles.
// lightweight-charts v5 has no native band series; this is the documented
// plugin mechanism (ISeriesPrimitive + IPrimitivePaneView + canvas renderer).

import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  SeriesType,
  Time,
} from 'lightweight-charts';
import type { ZoneSpec } from '@/types/market';

// Fills stay translucent so candles remain readable through stacked zones.
const COMPUTED_FILLS: Record<ZoneSpec['kind'], string> = {
  accumulation: 'rgba(16, 185, 129, 0.10)', // green — buy interest area
  distribution: 'rgba(239, 68, 68, 0.10)', // red — sell interest area
};
const AI_FILL = 'rgba(167, 139, 250, 0.12)'; // violet — AI-proposed zones
const BOT_FILL = 'rgba(249, 115, 22, 0.12)'; // orange — chart-bot entry bands

function zoneFill(zone: ZoneSpec): string {
  if (zone.source === 'ai') return AI_FILL;
  if (zone.source === 'bot') return BOT_FILL;
  return COMPUTED_FILLS[zone.kind];
}

interface ZoneRect {
  readonly top: number;
  readonly height: number;
  readonly fill: string;
}

class ZonesPaneRenderer implements IPrimitivePaneRenderer {
  private readonly rects: readonly ZoneRect[];

  constructor(rects: readonly ZoneRect[]) {
    this.rects = rects;
  }

  draw(target: CanvasRenderingTarget2D): void {
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      for (const rect of this.rects) {
        context.fillStyle = rect.fill;
        context.fillRect(0, rect.top, mediaSize.width, rect.height);
      }
    });
  }
}

class ZonesPaneView implements IPrimitivePaneView {
  private readonly source: ZonesPrimitive;

  constructor(source: ZonesPrimitive) {
    this.source = source;
  }

  zOrder(): PrimitivePaneViewZOrder {
    return 'bottom';
  }

  renderer(): IPrimitivePaneRenderer | null {
    const series = this.source.seriesApi();
    if (series === null) return null;
    const rects: ZoneRect[] = [];
    for (const zone of this.source.zones()) {
      const highY = series.priceToCoordinate(zone.high);
      const lowY = series.priceToCoordinate(zone.low);
      if (highY === null || lowY === null) continue;
      const top = Math.min(highY, lowY);
      rects.push({ top, height: Math.abs(lowY - highY), fill: zoneFill(zone) });
    }
    return rects.length > 0 ? new ZonesPaneRenderer(rects) : null;
  }
}

export class ZonesPrimitive implements ISeriesPrimitive<Time> {
  private zoneSpecs: readonly ZoneSpec[] = [];
  private series: ISeriesApi<SeriesType> | null = null;
  private requestUpdate: (() => void) | null = null;
  private readonly view: ZonesPaneView;

  constructor() {
    this.view = new ZonesPaneView(this);
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.series = param.series;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.series = null;
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return [this.view];
  }

  setZones(zones: readonly ZoneSpec[]): void {
    this.zoneSpecs = zones;
    this.requestUpdate?.();
  }

  zones(): readonly ZoneSpec[] {
    return this.zoneSpecs;
  }

  seriesApi(): ISeriesApi<SeriesType> | null {
    return this.series;
  }
}
