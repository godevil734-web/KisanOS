import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  TrendingUp,
  TrendingDown,
  AlertTriangle,
  Sparkles,
  RefreshCw,
  ArrowUpRight,
  ArrowDownRight,
  Gauge,
} from 'lucide-react';
import { api, MlForecastResponse } from '../services/api';
import { useLanguage } from '../context/LanguageContext';
import upCanonicalMarkets from '../data/upCanonicalMarkets.json';

interface CanonicalMarketOption {
  canonical_market: string;
  label: string;
  district: string;
}

interface MandiForecastCardProps {
  defaultMarket?: string;
  defaultCommodity?: string;
  districtHint?: string;
}

const PRIORITY_COMMODITIES = [
  'Potato',
  'Wheat',
  'Onion',
  'Tomato',
  'Rice',
  'Green Chilli',
  'Mustard',
  'Maize',
  'Garlic',
  'Cauliflower',
  'Brinjal',
  'Apple',
  'Banana',
  'Bengal Gram(Gram)(Whole)',
];

const safeNum = (v: unknown): number | null => {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  return null;
};

const DISTRICT_MATCH_ALIASES: Record<string, string> = {
  'gautam buddha nagar': 'gautam budh nagar',
  'kanpur nagar': 'kanpur',
  'kanpur dehat': 'kanpur',
  'prayagraj': 'allahabad',
  'ayodhya': 'faizabad',
  'bara banki': 'barabanki',
  'budaun': 'badaun',
  'bulandshahr': 'bulandshahar',
  'chitrakoot': 'chitrakut',
  'farrukhabad': 'farukhabad',
  'kannauj': 'kannuj',
  'mahrajganj': 'maharajganj',
  'pilibhit': 'pillibhit',
  'rae bareli': 'raebarelli',
  'shrawasti': 'shravasti',
  'siddharthnagar': 'siddharth nagar',
};

const normalizeCommodityOption = (crop?: string): string => {
  const raw = (crop || '').trim();
  if (!raw) return 'Potato';
  const lower = raw.toLowerCase();
  const exact = PRIORITY_COMMODITIES.find((c) => c.toLowerCase() === lower);
  if (exact) return exact;
  if (lower.includes('potato') || lower.includes('आलू') || lower.includes('aloo')) return 'Potato';
  if (lower.includes('wheat') || lower.includes('गेहूं') || lower.includes('gehu')) return 'Wheat';
  if (lower.includes('onion') || lower.includes('प्याज') || lower.includes('pyaz')) return 'Onion';
  if (lower.includes('tomato') || lower.includes('टमाटर') || lower.includes('tamatar')) return 'Tomato';
  if (lower.includes('paddy') || lower.includes('rice') || lower.includes('धान') || lower.includes('चावल')) return 'Rice';
  if (lower.includes('mustard') || lower.includes('सरसों') || lower.includes('sarson')) return 'Mustard';
  if (lower.includes('chilli') || lower.includes('मिर्च')) return 'Green Chilli';
  if (lower.includes('maize') || lower.includes('मक्का')) return 'Maize';
  if (lower.includes('garlic') || lower.includes('लहसुन')) return 'Garlic';
  if (lower.includes('gram') || lower.includes('चना') || lower.includes('chana')) return 'Bengal Gram(Gram)(Whole)';
  return 'Potato';
};

export const MandiForecastCard: React.FC<MandiForecastCardProps> = ({
  defaultMarket,
  defaultCommodity = 'Potato',
  districtHint,
}) => {
  const { language } = useLanguage();
  const isHi = language === 'hi';

  const marketsList = upCanonicalMarkets as CanonicalMarketOption[];

  const initialMarket = useMemo(() => {
    if (defaultMarket && marketsList.some((m) => m.canonical_market === defaultMarket)) {
      return defaultMarket;
    }
    if (districtHint) {
      const hintNorm = districtHint.trim().toLowerCase();
      const aliased = DISTRICT_MATCH_ALIASES[hintNorm] || hintNorm;
      const match = marketsList.find((m) => {
        const md = m.district.trim().toLowerCase();
        return md === hintNorm || md === aliased;
      });
      if (match) return match.canonical_market;
    }
    const agra = marketsList.find((m) => m.canonical_market === 'up::agra::agra_apmc')
      || marketsList.find((m) => m.canonical_market.includes('agra'));
    return agra?.canonical_market || marketsList[0]?.canonical_market || 'up::agra::agra_apmc';
  }, [defaultMarket, districtHint, marketsList]);

  const [selectedMarket, setSelectedMarket] = useState<string>(initialMarket);
  const [selectedCommodity, setSelectedCommodity] = useState<string>(() => normalizeCommodityOption(defaultCommodity));
  const [userChangedMarket, setUserChangedMarket] = useState<boolean>(false);
  const [forecast, setForecast] = useState<MlForecastResponse | null>(null);
  const [staleInfo, setStaleInfo] = useState<MlForecastResponse | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!userChangedMarket && initialMarket && initialMarket !== selectedMarket) {
      setSelectedMarket(initialMarket);
    }
  }, [initialMarket, userChangedMarket, selectedMarket]);

  const loadForecast = async (mkt: string, crop: string) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setIsLoading(true);
    setErrorMsg(null);
    setStaleInfo(null);
    try {
      const res = await api.getMlForecast(mkt, crop, controller.signal);
      if (controller.signal.aborted) return;

      if (res && res.success && res.available !== false && safeNum(res.current_price) !== null) {
        setForecast(res);
      } else if (res && res.reason === 'STALE_DATA') {
        const altMkt = res.district_fresh_alternative?.canonical_market;
        if (
          !defaultMarket &&
          !userChangedMarket &&
          altMkt &&
          altMkt !== mkt &&
          marketsList.some((m) => m.canonical_market === altMkt)
        ) {
          setSelectedMarket(altMkt);
          return;
        }
        setForecast(null);
        setStaleInfo(res);
        setErrorMsg(null);
      } else {
        setForecast(null);
        setErrorMsg(
          isHi
            ? 'इस मंडी/फसल का पूर्वानुमान अभी उपलब्ध नहीं है।'
            : 'Forecast data is currently unavailable for this market/commodity.'
        );
      }
    } catch (err: any) {
      if (err?.name === 'AbortError' || controller.signal.aborted) return;
      setForecast(null);
      setStaleInfo(null);
      setErrorMsg(
        isHi
          ? 'इस मंडी/फसल का पूर्वानुमान डेटा उपलब्ध नहीं है — ऊपर लाइव मंडी भाव देखें।'
          : 'Forecast unavailable for this minor mandi/crop — see live mandi rates above.'
      );
    } finally {
      if (!controller.signal.aborted) {
        setIsLoading(false);
      }
    }
  };

  useEffect(() => {
    loadForecast(selectedMarket, selectedCommodity);
    return () => {
      abortRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedMarket, selectedCommodity]);

  const cur = safeNum(forecast?.current_price);
  const t7 = safeNum(forecast?.predicted_price_t7);
  const t30 = safeNum(forecast?.predicted_price_t30);
  const shock = safeNum(forecast?.arrival_shock_ratio);
  const msp = safeNum(forecast?.official_msp);
  const mspRatio = safeNum(forecast?.price_to_msp_ratio);

  const delta7 = cur !== null && t7 !== null ? Math.round(t7 - cur) : null;
  const delta30 = cur !== null && t30 !== null ? Math.round(t30 - cur) : null;
  const pct7 =
    safeNum(forecast?.pct_change_t7) ??
    (cur !== null && cur > 0 && t7 !== null ? Math.round(((t7 - cur) / cur) * 1000) / 10 : null);
  const pct30 =
    safeNum(forecast?.pct_change_t30) ??
    (cur !== null && cur > 0 && t30 !== null ? Math.round(((t30 - cur) / cur) * 1000) / 10 : null);
  const modelLabel = forecast?.model_version || 'Exp D • LightGBM';

  const signalConfig = useMemo(() => {
    const sig = forecast?.signal;
    if (sig === 'CRASH_WARNING') {
      return {
        badge: isHi ? 'आवक अलर्ट — भाव गिर सकता है (CRASH WARNING)' : 'CRASH WARNING — Supply Surge',
        reason: isHi
          ? 'मंडी में आवक तेज़ी से बढ़ रही है, जिससे आगे भाव दबाव में आ सकते हैं।'
          : 'Mandi arrivals are surging above normal levels, creating near-term downward price pressure.',
        bg: 'bg-rose-50 border-rose-300',
        pill: 'bg-rose-600 text-white',
        icon: <AlertTriangle className="h-5 w-5 text-white shrink-0" />,
      };
    }
    if (sig === 'HOLD') {
      return {
        badge: isHi ? 'रोकें — भाव बढ़ेगा (HOLD)' : 'HOLD — Price Expected to Rise',
        reason: isHi
          ? 'आने वाले 7–30 दिनों में बेहतर भाव मिलने की संभावना है, फसल रोकना लाभदायक हो सकता है।'
          : 'Forecast models indicate stronger prices over the next 7–30 days; holding stock may improve returns.',
        bg: 'bg-emerald-50 border-emerald-300',
        pill: 'bg-[#176B45] text-white',
        icon: <TrendingUp className="h-5 w-5 text-white shrink-0" />,
      };
    }
    return {
      badge: isHi ? 'अभी बेचें (SELL NOW)' : 'SELL NOW — Optimal Window',
      reason: isHi
        ? 'आज का मंडी भाव स्थिर और अनुकूल है; अभी बिक्री करना सुरक्षित रहेगा।'
        : 'Current mandi price is near peak realization for this window; selling now is recommended.',
      bg: 'bg-amber-50 border-amber-300',
      pill: 'bg-amber-600 text-white',
      icon: <TrendingDown className="h-5 w-5 text-white shrink-0" />,
    };
  }, [forecast?.signal, isHi]);

  const shockStatus = useMemo(() => {
    if (shock === null) {
      return {
        label: isHi ? 'आवक डेटा प्रतीक्षारत' : 'Arrival Data Pending',
        pct: 30,
        barColor: 'bg-slate-300',
        textColor: 'text-slate-600',
      };
    }
    if (shock >= 1.5) {
      return {
        label: isHi ? 'अधिक आवक — भाव गिरने का जोखिम' : 'High Arrival Surge — Price Drop Risk',
        pct: Math.min(100, Math.round((shock / 2.2) * 100)),
        barColor: 'bg-rose-600',
        textColor: 'text-rose-700',
      };
    }
    if (shock >= 1.15) {
      return {
        label: isHi ? 'बढ़ती आवक' : 'Moderate Arrival Increase',
        pct: Math.min(85, Math.round((shock / 2.2) * 100)),
        barColor: 'bg-amber-500',
        textColor: 'text-amber-700',
      };
    }
    return {
      label: isHi ? 'सामान्य आवक' : 'Normal Supply',
      pct: Math.max(20, Math.min(60, Math.round((shock / 2.2) * 100))),
      barColor: 'bg-[#176B45]',
      textColor: 'text-[#176B45]',
    };
  }, [shock, isHi]);

  return (
    <section className="rounded-2xl bg-white border-2 border-[#E5E0D5] shadow-sm p-4 sm:p-6 space-y-4">
      {/* Header & Controls */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="h-11 w-11 rounded-xl bg-[#315C45] text-white flex items-center justify-center shrink-0 shadow-xs">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <h3 className="text-base sm:text-lg font-black text-[#17251D] leading-tight">
              {isHi
                ? 'ML भाव पूर्वानुमान और बेचें/रोकें सलाह'
                : 'ML Price Forecast & Sell vs. Hold Advisor'}
            </h3>
            <p className="text-xs text-[#637067]">
              {isHi
                ? `${modelLabel} (7-दिन और 30-दिन मंडी भाव + UPAG MSP व आवक विश्लेषण)`
                : `Powered by ${modelLabel} (UPAG MSP, 7-day & 30-day arrivals + agro-weather)`}
            </p>
          </div>
        </div>

        {/* Interactive Market + Commodity Selectors (min 48px touch target) */}
        <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2.5">
          <select
            value={selectedMarket}
            onChange={(e) => {
              setUserChangedMarket(true);
              setSelectedMarket(e.target.value);
            }}
            aria-label={isHi ? 'मंडी चुनें' : 'Select Mandi'}
            className="min-h-[48px] px-3.5 py-2 rounded-xl border-2 border-[#D8D2C4] bg-[#FAF9F5] text-sm font-bold text-[#26332C] focus:outline-none focus:border-[#315C45]"
          >
            {marketsList.map((m) => (
              <option key={m.canonical_market} value={m.canonical_market}>
                {m.label} ({m.district})
              </option>
            ))}
          </select>

          <select
            value={selectedCommodity}
            onChange={(e) => setSelectedCommodity(e.target.value)}
            aria-label={isHi ? 'फसल चुनें' : 'Select Commodity'}
            className="min-h-[48px] px-3.5 py-2 rounded-xl border-2 border-[#D8D2C4] bg-[#FAF9F5] text-sm font-bold text-[#26332C] focus:outline-none focus:border-[#315C45]"
          >
            {PRIORITY_COMMODITIES.map((crop) => (
              <option key={crop} value={crop}>
                {crop}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => loadForecast(selectedMarket, selectedCommodity)}
            disabled={isLoading}
            className="min-h-[48px] px-4 rounded-xl bg-[#315C45] hover:bg-[#264A37] text-white font-black text-sm flex items-center justify-center gap-2 cursor-pointer transition-colors disabled:opacity-60"
          >
            <RefreshCw className={`h-4 w-4 ${isLoading ? 'animate-spin' : ''}`} />
            <span>{isHi ? 'अपडेट' : 'Refresh'}</span>
          </button>
        </div>
      </div>

      {/* Loading State */}
      {isLoading && (
        <div className="p-6 rounded-xl bg-[#F7F5EF] border border-[#E5E0D5] text-center text-sm font-bold text-[#637067] animate-pulse">
          {isHi ? 'Exp D ML पूर्वानुमान तैयार हो रहा है...' : 'Loading Exp D forecast...'}
        </div>
      )}

      {/* Stale Data Guard Banner (never present old month/year quotes as current prices) */}
      {!isLoading && staleInfo && (
        <div className="p-4 rounded-xl bg-amber-50 border-2 border-amber-300 space-y-2.5 text-sm text-[#17251D]">
          <div className="font-black flex flex-wrap items-center gap-2 text-amber-900">
            <AlertTriangle className="h-4 w-4 text-amber-700 shrink-0" />
            <span>
              {isHi
                ? `ताज़ा आवक भाव प्रतीक्षारत — अंतिम दर्ज भाव: ${staleInfo.as_of_date || 'अज्ञात'} (${staleInfo.age_days ?? '?'} दिन पुराना)`
                : `Awaiting fresh arrival quote — last reported on ${staleInfo.as_of_date || 'unknown'} (${staleInfo.age_days ?? '?'} days ago)`}
            </span>
          </div>
          <p className="text-xs font-semibold text-[#4B5850]">
            {isHi
              ? `गलत अनुमान से बचाने के लिए 7 दिनों से पुराने डेटा पर पूर्वानुमान रोका गया है।${safeNum(staleInfo.last_observed_price) !== null ? ` अंतिम दर्ज भाव: ₹${Math.round(safeNum(staleInfo.last_observed_price)!).toLocaleString('en-IN')}/क्विंटल।` : ''}`
              : `To prevent inaccurate signals, automated forecasts are paused when mandi reports are over 7 days old.${safeNum(staleInfo.last_observed_price) !== null ? ` Last reported modal price: ₹${Math.round(safeNum(staleInfo.last_observed_price)!).toLocaleString('en-IN')}/quintal.` : ''}`}
          </p>
          {staleInfo.district_fresh_alternative?.canonical_market && (
            <button
              type="button"
              onClick={() => {
                setUserChangedMarket(true);
                setSelectedMarket(staleInfo.district_fresh_alternative!.canonical_market);
              }}
              className="px-3.5 py-2 rounded-lg bg-[#315C45] hover:bg-[#264A37] text-white text-xs font-black cursor-pointer transition-colors"
            >
              {isHi
                ? `जिले की सक्रिय मंडी देखें (${staleInfo.district_fresh_alternative.as_of_date || 'ताज़ा भाव'})`
                : `Switch to active ${staleInfo.district || 'district'} mandi (${staleInfo.district_fresh_alternative.as_of_date || 'fresh'})`}
            </button>
          )}
          {staleInfo.active_commodities_in_market && staleInfo.active_commodities_in_market.length > 0 && (
            <div className="pt-1 flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] font-bold text-[#4B5850]">
                {isHi ? 'इस मंडी की सक्रिय फसलें:' : 'Active crops in this mandi:'}
              </span>
              {staleInfo.active_commodities_in_market.slice(0, 6).map((cropName) => (
                <button
                  key={cropName}
                  type="button"
                  onClick={() => setSelectedCommodity(cropName)}
                  className="px-2.5 py-1 rounded-full bg-white border border-amber-400 hover:bg-amber-100 text-[#17251D] text-[11px] font-bold cursor-pointer transition-colors"
                >
                  {cropName}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Resilient Fallback if unavailable or empty (never render blank) */}
      {!isLoading && !staleInfo && (errorMsg || !forecast || cur === null) && (
        <div className="p-4 rounded-xl bg-[#F7F5EF] border border-[#D8D2C4] text-sm font-bold text-[#26332C]">
          {errorMsg || (
            isHi
              ? `${selectedCommodity} के लिए इस मंडी का पूर्वानुमान अभी उपलब्ध नहीं है।`
              : `Forecast is currently unavailable for ${selectedCommodity} in this mandi.`
          )}
        </div>
      )}

      {/* Forecast Results */}
      {!isLoading && !errorMsg && forecast && cur !== null && (
        <div className="space-y-4">
          {/* Action Decision Banner */}
          <div className={`p-4 rounded-xl border-2 ${signalConfig.bg} flex flex-col sm:flex-row sm:items-center justify-between gap-3`}>
            <div className="space-y-1.5">
              <span className={`inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full text-xs sm:text-sm font-black shadow-2xs ${signalConfig.pill}`}>
                {signalConfig.icon}
                <span>{signalConfig.badge}</span>
              </span>
              <p className="text-sm font-semibold text-[#17251D]">{signalConfig.reason}</p>
            </div>
            {forecast.as_of_date && (
              <div className="flex flex-col items-start sm:items-end gap-1 shrink-0">
                <span className="text-xs font-bold text-[#637067]">
                  {forecast.freshness === 'MONTHLY_ANCHORED'
                    ? (isHi
                        ? `Agmarknet मासिक आधार (${forecast.as_of_date})`
                        : `Agmarknet Monthly Anchor (${forecast.as_of_date})`)
                    : (isHi ? `दर्ज भाव दिनांक: ${forecast.as_of_date}` : `Latest Observed: ${forecast.as_of_date}`)}
                </span>
                {forecast.freshness === 'MONTHLY_ANCHORED' && (
                  <span className="px-2 py-0.5 rounded-full bg-white/80 border border-[#D8D2C4] text-[10px] font-bold text-[#315C45]">
                    {isHi ? 'नवंबर औसत + ताज़ा आवक व मौसम' : 'Nov 2026 Avg + Live Arrivals & Weather'}
                  </span>
                )}
              </div>
            )}
          </div>

          {/* 3-Column Price Trajectory */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            {/* Current Price */}
            <div className="p-4 rounded-xl bg-[#FAF9F5] border border-[#E5E0D5]">
              <div className="text-xs font-bold text-[#637067]">
                {forecast.freshness === 'MONTHLY_ANCHORED'
                  ? (isHi
                      ? `मासिक मंडी भाव (${forecast.as_of_date || 'नवंबर'})`
                      : `Monthly Avg Price (${forecast.as_of_date || 'Nov 2026'})`)
                  : (isHi
                      ? `दर्ज मंडी भाव (${forecast.as_of_date || 'ताज़ा'})`
                      : `Latest Observed (${forecast.as_of_date || 'Latest'})`)}
              </div>
              <div className="text-2xl font-black text-[#17251D] mt-1">
                ₹{Math.round(cur).toLocaleString('en-IN')}
                <span className="text-xs font-semibold text-[#637067] ml-1">/क्विंटल</span>
              </div>
              {msp !== null && (
                <div className="mt-1.5 text-[11px] font-bold text-[#315C45]">
                  {isHi ? 'सरकारी MSP:' : 'CACP MSP:'} ₹{Math.round(msp).toLocaleString('en-IN')}
                  {mspRatio !== null ? ` (${mspRatio.toFixed(2)}x)` : ''}
                </div>
              )}
            </div>

            {/* 7-Day Forecast */}
            <div className="p-4 rounded-xl bg-white border-2 border-[#E5E0D5]">
              <div className="text-xs font-bold text-[#637067]">
                {isHi ? '7-दिन अनुमान (t+7)' : '7-Day Forecast (t+7)'}
              </div>
              <div className="flex items-baseline justify-between gap-2 mt-1">
                <div className="text-2xl font-black text-[#17251D]">
                  {t7 !== null ? `₹${Math.round(t7).toLocaleString('en-IN')}` : '—'}
                </div>
                {delta7 !== null && (
                  <span
                    className={`inline-flex items-center gap-0.5 text-xs font-black px-2 py-0.5 rounded-full ${
                      delta7 >= 0 ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'
                    }`}
                  >
                    {delta7 >= 0 ? <ArrowUpRight className="h-3.5 w-3.5" /> : <ArrowDownRight className="h-3.5 w-3.5" />}
                    {delta7 >= 0 ? `+₹${delta7}` : `-₹${Math.abs(delta7)}`}
                    {pct7 !== null ? ` (${pct7 >= 0 ? '+' : ''}${pct7.toFixed(1)}%)` : ''}
                  </span>
                )}
              </div>
            </div>

            {/* 30-Day Forecast */}
            <div className="p-4 rounded-xl bg-white border-2 border-[#E5E0D5]">
              <div className="text-xs font-bold text-[#637067]">
                {isHi ? '30-दिन अनुमान (t+30)' : '30-Day Forecast (t+30)'}
              </div>
              <div className="flex items-baseline justify-between gap-2 mt-1">
                <div className="text-2xl font-black text-[#17251D]">
                  {t30 !== null ? `₹${Math.round(t30).toLocaleString('en-IN')}` : '—'}
                </div>
                {delta30 !== null && (
                  <span
                    className={`inline-flex items-center gap-0.5 text-xs font-black px-2 py-0.5 rounded-full ${
                      delta30 >= 0 ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'
                    }`}
                  >
                    {delta30 >= 0 ? <ArrowUpRight className="h-3.5 w-3.5" /> : <ArrowDownRight className="h-3.5 w-3.5" />}
                    {delta30 >= 0 ? `+₹${delta30}` : `-₹${Math.abs(delta30)}`}
                    {pct30 !== null ? ` (${pct30 >= 0 ? '+' : ''}${pct30.toFixed(1)}%)` : ''}
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* Mandi Arrival Shock Meter */}
          <div className="p-4 rounded-xl bg-[#FAF9F5] border border-[#E5E0D5] space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs sm:text-sm font-black text-[#26332C]">
                <Gauge className="h-4 w-4 text-[#315C45]" />
                <span>{isHi ? 'मंडी आवक दबाव मीटर (Arrival Shock)' : 'Mandi Arrival Shock Meter'}</span>
              </div>
              <span className={`text-xs sm:text-sm font-black ${shockStatus.textColor}`}>
                {shockStatus.label}
                {shock !== null ? ` (${shock.toFixed(2)}x)` : ''}
              </span>
            </div>
            <div className="h-2.5 w-full rounded-full bg-[#E5E0D5] overflow-hidden">
              <div
                className={`h-full rounded-full transition-all duration-300 ${shockStatus.barColor}`}
                style={{ width: `${shockStatus.pct}%` }}
              />
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
