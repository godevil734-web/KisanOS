import React, { useMemo, useState } from 'react';
import { 
  TrendingUp, 
  Calendar, 
  AlertCircle, 
  Info, 
  CheckCircle2, 
  ShieldCheck,
  ChevronDown
} from 'lucide-react';
import { 
  formatPriceHistoryForChart, 
  partitionIntoChartSegments, 
  generateSvgBrokenLinePath, 
  PricePoint 
} from '../utils/mandiChartData';
import { 
  hasPortalGapDisclaimer, 
  getPortalGapDisclaimerContent 
} from '../config/mandiMarketGovernance';
import { MandiPortalGapDisclaimer } from './MandiPortalGapDisclaimer';

export interface MandiPriceTrendChartProps {
  marketName: string;
  commodity: string;
  priceHistory: Array<{ date: string; price: number | null | undefined; minPrice?: number; maxPrice?: number }>;
  lang?: 'hi' | 'en';
  height?: number;
  className?: string;
}

export const MandiPriceTrendChart: React.FC<MandiPriceTrendChartProps> = ({
  marketName,
  commodity,
  priceHistory,
  lang = 'hi',
  height = 220,
  className = ''
}) => {
  const isHindi = lang === 'hi';
  const isDisclaimerHub = hasPortalGapDisclaimer(marketName);
  const [activePoint, setActivePoint] = useState<PricePoint | null>(null);

  // 1. Format price points with strict gap breaks
  const formattedData = useMemo(() => {
    return formatPriceHistoryForChart(priceHistory, { maxGapDays: 7 });
  }, [priceHistory]);

  // 2. Identify discrete segments
  const segments = useMemo(() => {
    return partitionIntoChartSegments(formattedData, 7);
  }, [formattedData]);

  // 3. Compute price extents for Y-axis scaling (ignoring nulls)
  const validPrices = useMemo(() => {
    return formattedData
      .map((d) => d.price)
      .filter((p): p is number => typeof p === 'number' && !isNaN(p) && p > 0);
  }, [formattedData]);

  const minPrice = validPrices.length > 0 ? Math.min(...validPrices) : 0;
  const maxPrice = validPrices.length > 0 ? Math.max(...validPrices) : 1000;
  const priceRange = maxPrice - minPrice || 100;
  const yMin = Math.max(0, Math.floor((minPrice - priceRange * 0.1) / 100) * 100);
  const yMax = Math.ceil((maxPrice + priceRange * 0.1) / 100) * 100;

  // 4. SVG coordinate mapping
  const svgWidth = 600;
  const svgHeight = height;
  const padding = { top: 20, right: 25, bottom: 35, left: 55 };
  const chartWidth = svgWidth - padding.left - padding.right;
  const chartHeight = svgHeight - padding.top - padding.bottom;

  const svgPoints = useMemo(() => {
    if (formattedData.length === 0) return [];
    const n = formattedData.length;

    return formattedData.map((d, idx) => {
      const x = padding.left + (idx / Math.max(1, n - 1)) * chartWidth;
      if (d.price === null || d.isGapBreak) {
        return { x, y: NaN, isNull: true, data: d };
      }
      const yNorm = (d.price - yMin) / (yMax - yMin || 1);
      const y = padding.top + chartHeight - yNorm * chartHeight;
      return { x, y, isNull: false, data: d };
    });
  }, [formattedData, yMin, yMax, chartWidth, chartHeight, padding.left, padding.top]);

  // 5. Generate broken SVG line path (strictly separates disconnected segments)
  const linePath = useMemo(() => {
    return generateSvgBrokenLinePath(svgPoints, svgHeight);
  }, [svgPoints, svgHeight]);

  // Count total gaps > 7 days
  const gapCount = useMemo(() => {
    return formattedData.filter((d) => d.isGapBreak).length;
  }, [formattedData]);

  return (
    <div className={`bg-white rounded-2xl border border-slate-200 p-5 shadow-xs space-y-4 ${className}`}>
      {/* Disclaimer Banner for Long-Gap Hubs */}
      {isDisclaimerHub && (
        <MandiPortalGapDisclaimer marketName={marketName} lang={lang} />
      )}

      {/* Header Info */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <div className="flex items-center gap-2">
            <TrendingUp className="h-5 w-5 text-emerald-600" />
            <h3 className="font-black text-slate-900 text-base">
              {isHindi ? `${marketName} - ${commodity} मूल्य रुझान` : `${marketName} - ${commodity} Price Trend`}
            </h3>
            {isDisclaimerHub && (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-black bg-amber-100 text-amber-800 border border-amber-300">
                Agmarknet 2.0
              </span>
            )}
          </div>
          <p className="text-xs text-slate-500 mt-0.5">
            {isHindi 
              ? `दैनिक मॉडल थोक भाव (₹/क्विंटल) • शून्य कृत्रिम भराव (Zero-Imputation)` 
              : `Daily wholesale modal rate (₹/quintal) • Strictly zero synthetic bridging`}
          </p>
        </div>

        {/* Gap Indicator Badge */}
        {gapCount > 0 && (
          <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-xl bg-slate-100 text-slate-700 text-xs font-semibold border border-slate-200 self-start sm:self-auto">
            <span className="h-2 w-2 rounded-full bg-amber-500" />
            <span>
              {isHindi 
                ? `${gapCount} रिपोर्टिंग अंतराल (चार्ट में रेखा टूटी हुई)` 
                : `${gapCount} reporting gap(s) (line intentionally broken)`}
            </span>
          </div>
        )}
      </div>

      {/* Chart Canvas */}
      <div className="relative overflow-x-auto">
        <svg
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="w-full h-auto select-none overflow-visible"
          style={{ minWidth: '400px', maxHeight: `${svgHeight}px` }}
        >
          {/* Y-Axis Grid Lines */}
          {[0, 0.25, 0.5, 0.75, 1].map((ratio) => {
            const y = padding.top + chartHeight * (1 - ratio);
            const val = Math.round(yMin + ratio * (yMax - yMin));
            return (
              <g key={ratio}>
                <line
                  x1={padding.left}
                  y1={y}
                  x2={padding.left + chartWidth}
                  y2={y}
                  stroke="#F1F5F9"
                  strokeWidth="1"
                />
                <text
                  x={padding.left - 8}
                  y={y + 3}
                  textAnchor="end"
                  className="text-[10px] fill-slate-400 font-mono font-medium"
                >
                  ₹{val}
                </text>
              </g>
            );
          })}

          {/* Broken Line Path (Strictly Null-Breaking) */}
          {linePath && (
            <path
              d={linePath}
              fill="none"
              stroke="#059669"
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          )}

          {/* Data Points */}
          {svgPoints.map((pt, idx) => {
            if (pt.isNull) {
              // Render subtle gap indicator line
              return (
                <line
                  key={`gap-${idx}`}
                  x1={pt.x}
                  y1={padding.top}
                  x2={pt.x}
                  y2={padding.top + chartHeight}
                  stroke="#F59E0B"
                  strokeWidth="1.5"
                  strokeDasharray="3 3"
                  opacity="0.6"
                />
              );
            }

            const isHovered = activePoint?.date === pt.data.date;

            return (
              <circle
                key={`pt-${idx}`}
                cx={pt.x}
                cy={pt.y}
                r={isHovered ? 5 : 2.5}
                className="fill-emerald-600 hover:fill-emerald-800 transition-all cursor-pointer"
                onMouseEnter={() => setActivePoint(pt.data)}
                onMouseLeave={() => setActivePoint(null)}
              />
            );
          })}

          {/* X-Axis Date Markers */}
          {formattedData.length > 0 && (
            <>
              <text
                x={padding.left}
                y={svgHeight - 10}
                textAnchor="start"
                className="text-[10px] fill-slate-400 font-mono"
              >
                {formattedData[0].date}
              </text>
              <text
                x={padding.left + chartWidth}
                y={svgHeight - 10}
                textAnchor="end"
                className="text-[10px] fill-slate-400 font-mono"
              >
                {formattedData[formattedData.length - 1].date}
              </text>
            </>
          )}
        </svg>

        {/* Hover Tooltip Overlay */}
        {activePoint && activePoint.price !== null && (
          <div className="absolute top-2 right-2 bg-slate-900/90 text-white backdrop-blur-md px-3 py-1.5 rounded-xl text-xs shadow-lg border border-slate-700 pointer-events-none">
            <div className="font-bold text-emerald-400">₹{activePoint.price.toLocaleString()} / क्विंटल</div>
            <div className="text-[10px] text-slate-300 font-mono flex items-center gap-1">
              <Calendar className="h-3 w-3" />
              <span>{activePoint.date}</span>
            </div>
          </div>
        )}
      </div>

      {/* Chart Footer Transparency Note */}
      <div className="flex items-center justify-between text-[11px] text-slate-500 pt-2 border-t border-slate-100 flex-wrap gap-2">
        <div className="flex items-center gap-1.5 text-emerald-800 font-semibold">
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
          <span>{isHindi ? '100% प्रामाणिक सरकारी भाव (No Mock/Interpolation)' : '100% Authentic Feed (No Mock)'}</span>
        </div>
        <div className="text-slate-400">
          {isHindi ? 'अंतराल की तिथियों में कोई रेखा नहीं खींची गई है।' : 'Gaps >7 days remain blank without diagonal interpolation.'}
        </div>
      </div>
    </div>
  );
};
