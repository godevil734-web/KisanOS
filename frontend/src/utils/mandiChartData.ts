/**
 * Mandi Price History Chart Utilities
 * Strict NA & Gap-Break Line Formatting
 *
 * Enforces zero-synthetic-imputation principles in UI visualizations:
 * 1. Missing dates inside gaps > 7 days are strictly represented as `null`/`NA`.
 * 2. Never fills `0` (which would display as a false crash to ₹0).
 * 3. Never bridges or draws a diagonal slope across hiatus windows.
 */

export interface PricePoint {
  date: string; // ISO date 'YYYY-MM-DD'
  price: number | null; // Wholesale modal price (null indicates authentic gap)
  minPrice?: number | null;
  maxPrice?: number | null;
  volumeTons?: number | null;
  isGapBreak?: boolean;
  gapDays?: number;
}

export interface ChartSegment {
  segmentId: number;
  startDate: string;
  endDate: string;
  points: PricePoint[];
}

/**
 * Parses date string safely to epoch timestamp in UTC
 */
function parseDateEpoch(dateStr: string): number {
  const parts = dateStr.split('-');
  if (parts.length === 3) {
    const year = parseInt(parts[0], 10);
    const month = parseInt(parts[1], 10) - 1;
    const day = parseInt(parts[2], 10);
    return Date.UTC(year, month, day);
  }
  return new Date(dateStr).getTime();
}

/**
 * Formats raw price observations for chart rendering with strict gap breaks.
 * If consecutive observations have a calendar gap > maxGapDays (default 7),
 * a null sentinel is inserted between them so line charts break automatically.
 */
export function formatPriceHistoryForChart(
  rawPoints: Array<{ date: string; price: number | null | undefined; [key: string]: any }>,
  options: { maxGapDays?: number; insertBreakPoints?: boolean } = {}
): PricePoint[] {
  const maxGapDays = options.maxGapDays ?? 7;
  const insertBreakPoints = options.insertBreakPoints ?? true;

  if (!rawPoints || rawPoints.length === 0) {
    return [];
  }

  // 1. Filter out invalid dates and sort strictly chronologically
  const sorted = [...rawPoints]
    .filter((pt) => Boolean(pt.date))
    .sort((a, b) => parseDateEpoch(a.date) - parseDateEpoch(b.date));

  const result: PricePoint[] = [];

  for (let i = 0; i < sorted.length; i++) {
    const current = sorted[i];
    const currentPrice = typeof current.price === 'number' && !isNaN(current.price) && current.price > 0 
      ? current.price 
      : null;

    if (i > 0) {
      const prev = sorted[i - 1];
      const prevEpoch = parseDateEpoch(prev.date);
      const currEpoch = parseDateEpoch(current.date);
      const daysDiff = Math.round((currEpoch - prevEpoch) / (1000 * 60 * 60 * 24));

      // If gap exceeds threshold (e.g. 7 days), insert a null sentinel point to break the line
      if (daysDiff > maxGapDays && insertBreakPoints) {
        // Calculate intermediate date right after previous point
        const gapStartDate = new Date(prevEpoch + 24 * 60 * 60 * 1000).toISOString().split('T')[0];
        
        result.push({
          date: gapStartDate,
          price: null, // STRICT NULL: breaks chart line
          isGapBreak: true,
          gapDays: daysDiff
        });
      }
    }

    result.push({
      date: current.date,
      price: currentPrice,
      minPrice: typeof current.minPrice === 'number' ? current.minPrice : null,
      maxPrice: typeof current.maxPrice === 'number' ? current.maxPrice : null,
      volumeTons: typeof current.volumeTons === 'number' ? current.volumeTons : null,
      isGapBreak: false
    });
  }

  return result;
}

/**
 * Splits a continuous list of points into discrete segments whenever a gap > maxGapDays occurs.
 * Useful for rendering multi-segment SVG paths without line bridging.
 */
export function partitionIntoChartSegments(
  points: PricePoint[],
  maxGapDays: number = 7
): ChartSegment[] {
  const segments: ChartSegment[] = [];
  let currentSegmentPoints: PricePoint[] = [];
  let segmentIndex = 1;

  for (let i = 0; i < points.length; i++) {
    const pt = points[i];

    if (pt.isGapBreak || pt.price === null) {
      if (currentSegmentPoints.length > 0) {
        segments.push({
          segmentId: segmentIndex++,
          startDate: currentSegmentPoints[0].date,
          endDate: currentSegmentPoints[currentSegmentPoints.length - 1].date,
          points: currentSegmentPoints
        });
        currentSegmentPoints = [];
      }
      continue;
    }

    if (currentSegmentPoints.length > 0) {
      const prev = currentSegmentPoints[currentSegmentPoints.length - 1];
      const daysDiff = Math.round((parseDateEpoch(pt.date) - parseDateEpoch(prev.date)) / (1000 * 60 * 60 * 24));
      
      if (daysDiff > maxGapDays) {
        segments.push({
          segmentId: segmentIndex++,
          startDate: currentSegmentPoints[0].date,
          endDate: prev.date,
          points: currentSegmentPoints
        });
        currentSegmentPoints = [];
      }
    }

    currentSegmentPoints.push(pt);
  }

  if (currentSegmentPoints.length > 0) {
    segments.push({
      segmentId: segmentIndex,
      startDate: currentSegmentPoints[0].date,
      endDate: currentSegmentPoints[currentSegmentPoints.length - 1].date,
      points: currentSegmentPoints
    });
  }

  return segments;
}

/**
 * Generates an SVG path string (`d="M ... L ... M ..."`) that naturally breaks
 * across gaps with zero line bridging.
 */
export function generateSvgBrokenLinePath(
  points: Array<{ x: number; y: number; isNull?: boolean }>,
  height: number
): string {
  let path = '';
  let inSegment = false;

  for (let i = 0; i < points.length; i++) {
    const pt = points[i];
    if (pt.isNull || isNaN(pt.y) || pt.y === null) {
      inSegment = false;
      continue;
    }

    const yClamped = Math.max(0, Math.min(height, pt.y));

    if (!inSegment) {
      path += `M ${pt.x.toFixed(1)} ${yClamped.toFixed(1)} `;
      inSegment = true;
    } else {
      path += `L ${pt.x.toFixed(1)} ${yClamped.toFixed(1)} `;
    }
  }

  return path.trim();
}
