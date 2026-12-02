import { 
  FarmerField, 
  FarmerCropRecord, 
  KisanPointsLedgerEntry, 
  FarmerTrustMetrics, 
  FarmerDigitalProfile,
  DashboardDesign,
  DashboardAppearanceSetting,
  ThreeWayComparisonResult
} from '../types';
import aliasDictionary from '../data/step2_4_alias_dictionary.json';
import upCanonicalMarkets from '../data/upCanonicalMarkets.json';

function resolveApiBase(): string {
  let base = (import.meta as any).env?.VITE_API_BASE || '/api';
  if (base && !base.startsWith('http') && !base.startsWith('/')) {
    base = `https://${base}`;
  }
  if (base.endsWith('/')) {
    base = base.slice(0, -1);
  }
  if (base.startsWith('http') && !base.endsWith('/api')) {
    base = `${base}/api`;
  }
  return base;
}

const API_BASE = resolveApiBase();

function getAuthHeader(): Record<string, string> {
  const token = localStorage.getItem('kc_token');
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  const headers = {
    'Content-Type': 'application/json',
    ...getAuthHeader(),
    ...(options.headers || {})
  };

  const controller = new AbortController();
  const callerSignal = options.signal;
  const onCallerAbort = () => controller.abort();
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort();
    } else {
      callerSignal.addEventListener('abort', onCallerAbort, { once: true });
    }
  }
  const timeoutId = setTimeout(() => controller.abort(), 15000);

  try {
    const response = await fetch(`${API_BASE}${endpoint}`, {
      credentials: 'include',
      ...options,
      signal: controller.signal,
      headers
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({ error: 'Request failed' }));
      const err: any = new Error(errorData.message || errorData.error || `HTTP ${response.status}`);
      err.code = errorData.error;
      throw err;
    }

    return response.json();
  } finally {
    clearTimeout(timeoutId);
    if (callerSignal) {
      callerSignal.removeEventListener('abort', onCallerAbort);
    }
  }
}

interface LiveForecastBundle {
  metadata?: {
    model?: string;
    experiment?: string;
    latest_as_of_date?: string;
  };
  forecasts?: Record<string, Partial<MlForecastResponse>>;
}

interface IndexedForecastBundle {
  bundle: LiveForecastBundle;
  exactLower: Map<string, Partial<MlForecastResponse>>;
  byDistrictCrop: Map<string, Partial<MlForecastResponse>>;
  byMarketActiveCrops: Map<string, string[]>;
}

const DISTRICT_NORM_ALIASES: Record<string, string> = {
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
  'kheri': 'khiri lakhimpur',
  'mahrajganj': 'maharajganj',
  'pilibhit': 'pillibhit',
  'rae bareli': 'raebarelli',
  'shrawasti': 'shravasti',
  'siddharthnagar': 'siddharth nagar',
};

const COMMODITY_SYNONYMS: Record<string, string[]> = {
  potato: ['potato'],
  aloo: ['potato'],
  wheat: ['wheat'],
  gehu: ['wheat'],
  onion: ['onion'],
  pyaz: ['onion'],
  tomato: ['tomato'],
  tamatar: ['tomato'],
  rice: ['rice', 'paddy(dhan)(common)', 'paddy(common)'],
  paddy: ['paddy(dhan)(common)', 'paddy(common)', 'rice'],
  'paddy(dhan)(common)': ['paddy(dhan)(common)', 'paddy(common)', 'rice'],
  'paddy(common)': ['paddy(common)', 'paddy(dhan)(common)', 'rice'],
  mustard: ['mustard'],
  sarson: ['mustard'],
  'green chilli': ['green chilli'],
  maize: ['maize'],
  garlic: ['garlic'],
  cauliflower: ['cauliflower'],
  brinjal: ['brinjal'],
  apple: ['apple'],
  banana: ['banana'],
  chana: ['bengal gram(gram)(whole)'],
  'bengal gram(gram)(whole)': ['bengal gram(gram)(whole)'],
};

function normText(v: string): string {
  return v.trim().toLowerCase().replace(/\s+/g, ' ');
}

function normDistrict(v: string): string {
  const s = normText(v).replace(/[^a-z0-9 ]/g, ' ').replace(/\s+/g, ' ').trim();
  return DISTRICT_NORM_ALIASES[s] || s;
}

const MARKET_ALIAS_TO_CANONICAL: Map<string, string> = (() => {
  const m = new Map<string, string>();
  const pairs = (aliasDictionary as any)?.approved_pairs || [];
  for (const p of pairs) {
    if (!p?.canonical_market) continue;
    const cm = String(p.canonical_market);
    m.set(normText(cm), cm);
    if (p.raw_alias) m.set(normText(String(p.raw_alias)), cm);
    if (p.raw_market_late) m.set(normText(String(p.raw_market_late)), cm);
  }
  const markets = (upCanonicalMarkets as any[]) || [];
  for (const opt of markets) {
    if (!opt?.canonical_market) continue;
    const cm = String(opt.canonical_market);
    m.set(normText(cm), cm);
    if (opt.label) {
      const lbl = normText(String(opt.label));
      m.set(lbl, cm);
      m.set(lbl.replace(/ apmc$/, '').trim(), cm);
    }
  }
  return m;
})();

let cachedIndexedForecasts: IndexedForecastBundle | null = null;
let inFlightForecastPromise: Promise<IndexedForecastBundle | null> | null = null;

function buildForecastIndex(bundle: LiveForecastBundle): IndexedForecastBundle {
  const exactLower = new Map<string, Partial<MlForecastResponse>>();
  const byDistrictCrop = new Map<string, Partial<MlForecastResponse>>();
  const byMarketActiveCropsMap = new Map<string, Set<string>>();
  const forecasts = bundle.forecasts || {};

  const freshnessRank = (e?: Partial<MlForecastResponse>): number => {
    if (!e || e.available === false) return 0;
    return e.freshness === 'MONTHLY_ANCHORED' ? 1 : 2;
  };

  for (const [k, entry] of Object.entries(forecasts)) {
    const parts = k.split('::');
    const rawCrop = parts[parts.length - 1] || entry.commodity || '';
    const rawMkt = parts.slice(0, parts.length - 1).join('::') || entry.canonical_market || '';
    exactLower.set(`${normText(rawMkt)}::${normText(rawCrop)}`, entry);

    if (entry.available !== false && rawCrop) {
      const mkKey = normText(rawMkt);
      if (!byMarketActiveCropsMap.has(mkKey)) {
        byMarketActiveCropsMap.set(mkKey, new Set<string>());
      }
      byMarketActiveCropsMap.get(mkKey)!.add(String(entry.commodity || rawCrop));
    }

    const dist = entry.district ? normDistrict(entry.district) : (parts[1] ? normDistrict(parts[1].replace(/_/g, ' ')) : '');
    if (dist) {
      const dcKey = `${dist}::${normText(rawCrop)}`;
      const existing = byDistrictCrop.get(dcKey);
      const entryRank = freshnessRank(entry);
      const existingRank = freshnessRank(existing);
      const isMainHub = rawMkt.endsWith(`::${dist.replace(/\s+/g, '_')}_apmc`);
      const existingIsMainHub = existing?.canonical_market
        ? String(existing.canonical_market).endsWith(`::${dist.replace(/\s+/g, '_')}_apmc`)
        : false;
      // Prefer FRESH daily > MONTHLY_ANCHORED > STALE_DATA; tie-break main district APMC within same tier
      const shouldReplace =
        !existing ||
        entryRank > existingRank ||
        (entryRank === existingRank && isMainHub && !existingIsMainHub);
      if (shouldReplace) {
        byDistrictCrop.set(dcKey, entry);
      }
    }
  }
  const byMarketActiveCrops = new Map<string, string[]>();
  for (const [mk, cropsSet] of byMarketActiveCropsMap.entries()) {
    byMarketActiveCrops.set(mk, Array.from(cropsSet).sort());
  }
  return { bundle, exactLower, byDistrictCrop, byMarketActiveCrops };
}

async function loadLiveForecastsBundle(signal?: AbortSignal): Promise<IndexedForecastBundle | null> {
  if (cachedIndexedForecasts) return cachedIndexedForecasts;
  if (signal?.aborted) {
    throw new DOMException('Aborted', 'AbortError');
  }

  if (!inFlightForecastPromise) {
    inFlightForecastPromise = fetch('/data/live_forecasts.json', { cache: 'no-cache' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data && data.forecasts) {
          cachedIndexedForecasts = buildForecastIndex(data);
          return cachedIndexedForecasts;
        }
        return null;
      })
      .catch(() => null)
      .finally(() => {
        inFlightForecastPromise = null;
      });
  }

  return inFlightForecastPromise;
}

export function resolveForecastEntry(
  indexed: IndexedForecastBundle,
  marketInput: string,
  commodityInput: string
): Partial<MlForecastResponse> | null {
  const mRaw = marketInput.trim();
  const cNorm = normText(commodityInput);
  const cCandidates = COMMODITY_SYNONYMS[cNorm] || [cNorm];

  const mNorm = normText(mRaw);
  const resolvedMkt = MARKET_ALIAS_TO_CANONICAL.get(mNorm) || MARKET_ALIAS_TO_CANONICAL.get(mNorm.replace(/ apmc$/, '').trim()) || mRaw;
  const mCandidates = Array.from(new Set([mNorm, normText(resolvedMkt)]));

  // 1. Exact or normalized canonical + alias lookup
  for (const mc of mCandidates) {
    for (const cc of cCandidates) {
      const hit = indexed.exactLower.get(`${mc}::${cc}`);
      if (hit) return hit;
    }
  }

  // 2. District + crop fallback (handles e.g. "Agra", "Kanpur", "Gautam Buddha Nagar", "Lucknow", "Varanasi")
  const distCandidate = mRaw.includes('::')
    ? normDistrict((mRaw.split('::')[1] || '').replace(/_/g, ' '))
    : normDistrict(mRaw.replace(/ apmc$/i, '').trim());
  if (distCandidate) {
    for (const cc of cCandidates) {
      const distHit = indexed.byDistrictCrop.get(`${distCandidate}::${cc}`);
      if (distHit) return distHit;
    }
  }

  return null;
}

  export const api = {
  // Auth
  sendOtp: (identifier: string) => 
    request<any>('/auth/otp/send', { 
      method: 'POST', 
      body: JSON.stringify(identifier.includes('@') ? { email: identifier } : { phone: identifier }) 
    }),
  sendEmailOtp: (email: string) =>
    request<any>('/auth/send-email-otp', { method: 'POST', body: JSON.stringify({ email }) }),
  verifyOtp: (data: { phone?: string; email?: string; code: string; otp?: string; expectedRole?: string }) => 
    request<any>('/auth/otp/verify', { method: 'POST', body: JSON.stringify(data) }),
  verifyEmailOtp: (data: { email: string; otp: string; expectedRole?: string }) =>
    request<any>('/auth/verify-email-otp', { method: 'POST', body: JSON.stringify(data) }),
  initSignup: (data: any) =>
    request<any>('/auth/signup/init', { method: 'POST', body: JSON.stringify(data) }),
  resendSignupOtp: (signupToken: string) =>
    request<any>('/auth/signup/resend', { method: 'POST', body: JSON.stringify({ signupToken }) }),
  verifySignup: (data: { signupToken: string; code: string }) =>
    request<any>('/auth/signup/verify', { method: 'POST', body: JSON.stringify(data) }),
  signupFarmer: (data: { name: string; phone: string; villageDistrict: string; mainCrops: string[]; password?: string }) =>
    request<any>('/auth/signup/farmer', { method: 'POST', body: JSON.stringify(data) }),
  signupBusiness: (data: { role: string; businessName: string; contactPerson: string; mobile: string; email: string; city: string; password: string }) =>
    request<any>('/auth/signup/business', { method: 'POST', body: JSON.stringify(data) }),
  googleInit: (data: { credential?: string; googleUser?: any }) =>
    request<any>('/auth/google/init', { method: 'POST', body: JSON.stringify(data) }),
  googleVerifyOtp: (data: { tempToken: string; code: string }) =>
    request<any>('/auth/google/verify-otp', { method: 'POST', body: JSON.stringify(data) }),
  googleRegister: (data: any) =>
    request<any>('/auth/google/register', { method: 'POST', body: JSON.stringify(data) }),
  googleResendOtp: (email: string) =>
    request<any>('/auth/google/resend-otp', { method: 'POST', body: JSON.stringify({ email }) }),
  login: (data: any) => request<any>('/auth/login', { method: 'POST', body: JSON.stringify(data) }),
  logout: () => request<any>('/auth/logout', { method: 'POST' }),
  demoSwitch: (role: string) => request<any>('/auth/demo-switch', { method: 'POST', body: JSON.stringify({ role }) }),
  getMe: () => request<any>('/auth/me'),

  // Crops
  getCrops: () => request<any[]>('/crops'),
  addCrop: (data: any) => request<any>('/crops', { method: 'POST', body: JSON.stringify(data) }),

  // Listings
  getListings: (params: Record<string, string> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/listings${query ? `?${query}` : ''}`);
  },
  createListing: (data: any) => request<any>('/listings', { method: 'POST', body: JSON.stringify(data) }),
  verifyListing: (id: string) => request<any>(`/listings/${id}/verify`, { method: 'POST' }),
  updateListingStatus: (id: string, status: string) => 
    request<any>(`/listings/${id}/status`, { method: 'PATCH', body: JSON.stringify({ status }) }),

  // Requirements
  getRequirements: (params: Record<string, string> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/requirements${query ? `?${query}` : ''}`);
  },
  createRequirement: (data: any) => request<any>('/requirements', { method: 'POST', body: JSON.stringify(data) }),

  // Matches
  getListingMatches: (listingId: string) => request<any>(`/matches/listing/${listingId}`),
  getRequirementMatches: (reqId: string) => request<any>(`/matches/requirement/${reqId}`),

  // Offers
  getOffers: () => request<any[]>('/offers'),
  getSentOffers: () => request<any[]>('/offers/sent'),
  getIncomingOffers: () => request<any[]>('/offers/incoming'),
  createOffer: (data: any) => request<any>('/offers', { method: 'POST', body: JSON.stringify(data) }),
  acceptOffer: (id: string) => request<any>(`/offers/${id}/accept`, { method: 'POST' }),
  counterOffer: (id: string, data: { counterPricePerKg: number; counterQuantityTons: number; pickupTerms?: string; deliveryTerms?: string; targetDate?: string; date?: string; message?: string }) => 
    request<any>(`/offers/${id}/counter`, { method: 'POST', body: JSON.stringify(data) }),
  rejectOffer: (id: string, reason?: string) => 
    request<any>(`/offers/${id}/reject`, { method: 'POST', body: JSON.stringify({ reason }) }),
  updateOfferStatus: (id: string, status: string) => 
    request<any>(`/offers/${id}/status`, { method: 'PUT', body: JSON.stringify({ status }) }),

  // Orders & Deals
  getOrders: () => request<any[]>('/orders'),
  getOrder: (id: string) => request<any>(`/orders/${id}`),
  getDeals: () => request<any[]>('/deals'),
  getDeal: (id: string) => request<any>(`/deals/${id}`),
  updateOrderStatus: (id: string, status: string, note?: string) => 
    request<any>(`/orders/${id}/status`, { method: 'PUT', body: JSON.stringify({ status, note }) }),

  // Aggregator
  getAggregatorProfile: () => request<any>('/aggregators/profile'),
  subscribeAggregator: (data: any) => request<any>('/aggregators/subscribe', { method: 'POST', body: JSON.stringify(data) }),

  // Supply Network & Procurement
  getNearbyBuyers: (params: Record<string, any> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/buyers/nearby${query ? `?${query}` : ''}`);
  },
  getNearbyFarmerSupply: (params: Record<string, any> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/farmer-supply/nearby${query ? `?${query}` : ''}`);
  },
  getAggregatorDemand: (params: Record<string, any> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/aggregator/demand${query ? `?${query}` : ''}`);
  },
  getAggregatorSupply: (params: Record<string, any> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/aggregator/supply${query ? `?${query}` : ''}`);
  },
  getProcurementPlans: () => request<any[]>('/aggregator/procurement-plans'),
  createProcurementPlan: (data: any) => 
    request<any>('/aggregator/procurement-plans', { method: 'POST', body: JSON.stringify(data) }),
  updateProcurementPlan: (id: string, data: any) => 
    request<any>(`/aggregator/procurement-plans/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  createBatchFromPlan: (id: string, data: any = {}) => 
    request<any>(`/aggregator/procurement-plans/${id}/create-batch`, { method: 'POST', body: JSON.stringify(data) }),
  cancelProcurementPlan: (id: string) =>
    request<any>(`/aggregator/procurement-plans/${id}/cancel`, { method: 'POST' }),
  getPlanAllocations: (id: string) =>
    request<any>(`/aggregator/procurement-plans/${id}/allocations`),
  getFarmerProcurementAllocations: () =>
    request<any[]>('/farmer/procurement-allocations'),

  // AI Recommendation
  getAiBuyerRecommendation: (data: any) => 
    request<any>('/ai/buyer-recommendation', { method: 'POST', body: JSON.stringify(data) }),
  sendKisanSaathiMessage: (data: { message: string; history?: any[] }) =>
    request<any>('/ai/kisan-saathi/chat', { method: 'POST', body: JSON.stringify(data) }),

  // Batches
  getBatches: () => request<any[]>('/batches'),
  createBatch: (data: any) => request<any>('/batches', { method: 'POST', body: JSON.stringify(data) }),
  addFarmerToBatch: (batchId: string, data: any) => 
    request<any>(`/batches/${batchId}/add-farmer`, { method: 'POST', body: JSON.stringify(data) }),

  // Cold Storage
  getStorageFacilities: () => request<any[]>('/storage'),
  getStorageFacility: (id: string) => request<any>(`/storage/${id}`),
  bookStorage: (data: any) => request<any>('/storage/book', { method: 'POST', body: JSON.stringify(data) }),
  getMyStorageBookings: () => request<any[]>('/storage/bookings/my'),
  calculateStorageScenario: (data: any) => request<any>('/storage/scenario', { method: 'POST', body: JSON.stringify(data) }),
  get3WayRealizationComparison: (params: any) => request<ThreeWayComparisonResult>('/net-realization/3way-comparison', { method: 'POST', body: JSON.stringify(params) }),

  // Transporters
  getTransporters: () => request<any[]>('/transporters'),
  calculateRoute: (data: any) => request<any>('/transporters/calculate-route', { method: 'POST', body: JSON.stringify(data) }),

  // Market Prices
  getMarketPrices: (params: Record<string, string> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/market-prices${query ? `?${query}` : ''}`);
  },
  getHistoricalClearingPrices: (params: Record<string, string> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any>(`/market-prices/historical-clearing${query ? `?${query}` : ''}`);
  },

  // Real Government Mandi Prices (Agmarknet & data.gov.in)
  getMandiLocations: () => request<{ success: boolean; states: MandiLocationState[] }>('/mandi-locations'),
  getMandiPrices: (params: { state: string; district?: string; commodity?: string; date?: string; limit?: number; refresh?: boolean }) => {
    const q = new URLSearchParams();
    if (params.state) q.append('state', params.state);
    if (params.district) q.append('district', params.district);
    if (params.commodity) q.append('commodity', params.commodity);
    if (params.date) q.append('date', params.date);
    q.append('limit', String(params.limit || 500));
    if (params.refresh) q.append('refresh', 'true');
    return request<MandiPricesResponse>(`/mandi-prices?${q.toString()}`, {
      cache: 'no-store',
      headers: { 'Cache-Control': 'no-cache, no-store, must-revalidate' }
    });
  },
  getMlForecast: async (canonicalMarket: string, commodity: string, signal?: AbortSignal): Promise<MlForecastResponse> => {
    const indexed = await loadLiveForecastsBundle(signal);
    if (signal?.aborted) {
      throw new DOMException('Aborted', 'AbortError');
    }

    if (indexed?.bundle?.forecasts) {
      const entry = resolveForecastEntry(indexed, canonicalMarket, commodity);
      const modelVer = indexed.bundle.metadata?.model || 'Exp D • LightGBM';
      if (entry && entry.available !== false && typeof entry.current_price === 'number') {
        return {
          success: true,
          available: true,
          freshness: entry.freshness || 'FRESH',
          price_source: entry.price_source || 'daily_spot',
          age_days: entry.age_days,
          model_version: modelVer,
          canonical_market: entry.canonical_market || canonicalMarket,
          commodity: entry.commodity || commodity,
          district: entry.district,
          as_of_date: entry.as_of_date,
          current_price: entry.current_price,
          predicted_price_t7: entry.predicted_price_t7,
          predicted_price_t30: entry.predicted_price_t30,
          pct_change_t7: entry.pct_change_t7,
          pct_change_t30: entry.pct_change_t30,
          arrival_shock_ratio: entry.arrival_shock_ratio ?? null,
          normalized_arrival_per_market: entry.normalized_arrival_per_market ?? null,
          official_msp: entry.official_msp ?? null,
          price_to_msp_ratio: entry.price_to_msp_ratio ?? null,
          signal: entry.signal || 'SELL_NOW'
        };
      }
      const mNormKey = normText(MARKET_ALIAS_TO_CANONICAL.get(normText(canonicalMarket)) || canonicalMarket);
      const activeCropsInMkt = indexed.byMarketActiveCrops.get(mNormKey) || [];
      if (entry && entry.available === false) {
        const distKey = entry.district ? `${normDistrict(entry.district)}::${normText(entry.commodity || commodity)}` : '';
        const alt = distKey ? indexed.byDistrictCrop.get(distKey) : undefined;
        const freshAlt =
          alt && alt.available !== false && alt.canonical_market && alt.canonical_market !== (entry.canonical_market || canonicalMarket)
            ? {
                canonical_market: String(alt.canonical_market),
                commodity: String(alt.commodity || commodity),
                district: alt.district,
                as_of_date: alt.as_of_date,
                current_price: alt.current_price,
              }
            : undefined;
        return {
          success: true,
          available: false,
          reason: entry.reason || 'STALE_DATA',
          message: entry.as_of_date
            ? `Latest mandi report is from ${entry.as_of_date} (${entry.age_days ?? '?'} days old); prediction paused until fresh arrivals arrive.`
            : 'Mandi data is currently stale; prediction paused until fresh arrivals arrive.',
          model_version: modelVer,
          canonical_market: entry.canonical_market || canonicalMarket,
          commodity: entry.commodity || commodity,
          district: entry.district,
          as_of_date: entry.as_of_date,
          age_days: entry.age_days,
          last_observed_price: entry.last_observed_price,
          district_fresh_alternative: freshAlt,
          active_commodities_in_market: activeCropsInMkt,
        };
      }
      return {
        success: true,
        available: false,
        reason: 'NO_HISTORY',
        message: 'No historical forecast data available for this market and commodity.',
        model_version: modelVer,
        active_commodities_in_market: activeCropsInMkt,
      };
    }

    const q = new URLSearchParams({
      canonical_market: canonicalMarket,
      commodity
    });
    return request<MlForecastResponse>(`/ml-forecast?${q.toString()}`, {
      cache: 'no-store',
      signal,
      headers: { 'Cache-Control': 'no-cache, no-store, must-revalidate' }
    });
  },

  getWeatherForecast: (params?: { lat?: number; lon?: number }) => {
    const q = new URLSearchParams();
    if (params?.lat !== undefined) q.append('lat', String(params.lat));
    if (params?.lon !== undefined) q.append('lon', String(params.lon));
    return request<FarmWeatherResponse>(`/weather/forecast${q.toString() ? `?${q.toString()}` : ''}`);
  },

  // Location Intelligence
  detectLocation: () => request<ApiLocationResponse>('/location/detect'),
  reverseGeocode: (lat: number, lon: number) => request<ApiLocationResponse>(`/location/reverse-geocode?lat=${lat}&lon=${lon}`),
  geocodeLocation: (query: string) => request<ApiLocationResponse>(`/location/geocode?query=${encodeURIComponent(query)}`),

  // Forecasts & AI
  getRegionalForecasts: () => request<any[]>('/forecasts/regional'),
  predictYield: (data: any) => request<any>('/forecasts/predict-yield', { method: 'POST', body: JSON.stringify(data) }),
  analyzeProduceCV: (data: any) => request<any>('/forecasts/cv-quality', { method: 'POST', body: JSON.stringify(data) }),

  // Admin
  getAdminStats: () => request<any>('/admin/stats'),
  getAdminUsers: () => request<any[]>('/admin/users'),
  toggleUserVerify: (userId: string) => request<any>(`/admin/users/${userId}/verify`, { method: 'PUT' }),
  getSubscriptionPlans: () => request<any[]>('/admin/plans'),
  updateSubscriptionPlan: (id: string, data: any) => request<any>(`/admin/plans/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  resetDemoData: () => request<any>('/admin/reset-demo', { method: 'POST', body: JSON.stringify({ confirm: 'RESET_DEMO' }) }),
  getPendingApprovals: () => request<any[]>('/admin/pending-approvals'),
  approveUser: (userId: string) => request<any>(`/admin/users/${userId}/approve`, { method: 'POST' }),
  rejectUser: (userId: string, reason?: string) => request<any>(`/admin/users/${userId}/reject`, { method: 'POST', body: JSON.stringify({ reason }) }),
  blockUser: (userId: string) => request<any>(`/admin/users/${userId}/block`, { method: 'POST' }),
  unblockUser: (userId: string) => request<any>(`/admin/users/${userId}/unblock`, { method: 'POST' }),
  makeUserAdmin: (userId: string) => request<any>(`/admin/users/${userId}/make-admin`, { method: 'POST' }),
  deleteUser: (userId: string) => request<any>(`/admin/users/${userId}`, { method: 'DELETE' }),
  bulkApproveUsers: (userIds: string[]) => request<{ success: boolean; message: string; approvedCount: number }>('/admin/users/bulk-approve', { method: 'POST', body: JSON.stringify({ userIds }) }),
  bulkDeleteUsers: (userIds: string[]) => request<{ success: boolean; message: string; deletedCount: number }>('/admin/users/bulk-delete', { method: 'POST', body: JSON.stringify({ userIds }) }),
  updateUserRole: (userId: string, role: string) => request<any>(`/admin/users/${userId}/role`, { method: 'POST', body: JSON.stringify({ role }) }),
  revealUserPhone: (userId: string) => request<{ id: string; phone: string }>(`/admin/users/${userId}/reveal-phone`, { method: 'POST' }),
  getAuditLogs: (params: { action?: string; limit?: number | string; offset?: number | string } = {}) => {
    const cleanParams: Record<string, string> = {};
    if (params.action) cleanParams.action = params.action;
    if (params.limit !== undefined) cleanParams.limit = String(params.limit);
    if (params.offset !== undefined) cleanParams.offset = String(params.offset);
    const query = new URLSearchParams(cleanParams).toString();
    return request<any[]>(`/admin/audit-logs${query ? `?${query}` : ''}`);
  },

  // Farmer Dashboard Appearance (Admin-controlled UI/UX)
  getFarmerDashboardAppearance: () => request<DashboardAppearanceSetting>('/settings/farmer-dashboard-appearance', { cache: 'no-store' }),
  getAdminDashboardAppearance: () => request<{ activeSetting: DashboardAppearanceSetting; designs: DashboardDesign[] }>('/admin/dashboard-appearance'),
  updateFarmerDashboardAppearance: (data: { activeDesignId: string; theme?: string; layout?: string }) =>
    request<{ success: boolean; message: string; setting: DashboardAppearanceSetting }>('/admin/dashboard-appearance', {
      method: 'PUT',
      body: JSON.stringify(data)
    }),
  restoreClassicDashboardAppearance: () =>
    request<{ success: boolean; message: string; setting: DashboardAppearanceSetting }>('/admin/dashboard-appearance/restore', {
      method: 'POST'
    }),

  // Theme Palette Customization
  getThemePaletteDraft: (designId: string) =>
    request<{ success: boolean; draft: any; updatedAt: string | null }>(`/admin/theme-palette/draft/${designId}`),
  saveThemePaletteDraft: (designId: string, palette: any) =>
    request<{ success: boolean; message: string; draft: any; updatedAt: string }>(`/admin/theme-palette/draft/${designId}`, {
      method: 'PUT',
      body: JSON.stringify({ palette })
    }),
  publishThemePalette: (designId: string, palette: any) =>
    request<{ success: boolean; message: string; publishedPalette: any; updatedAt: string }>(`/admin/theme-palette/publish/${designId}`, {
      method: 'POST',
      body: JSON.stringify({ palette })
    }),
  restoreDefaultPalette: (designId: string) =>
    request<{ success: boolean; message: string; publishedPalette: any }>(`/admin/theme-palette/restore-default/${designId}`, {
      method: 'POST'
    }),
  getPublishedThemePalette: (designId: string) =>
    request<{ success: boolean; palette: any; updatedAt: string | null; isDefault?: boolean }>(`/settings/theme-palette/${designId}`),


  // Notifications
  getNotifications: () => request<any[]>('/notifications'),
  markNotificationRead: (id: string) => request<any>(`/notifications/${id}/read`, { method: 'PUT' }),

  // NaLamKI / ITU-T Digital Farm Activity & Traceability (Annex A.16)
  getActivities: (params: Record<string, string> = {}) => {
    const query = new URLSearchParams(params).toString();
    return request<any[]>(`/activities${query ? `?${query}` : ''}`);
  },
  getActivityById: (id: string) => request<any>(`/activities/${id}`),
  createActivity: (data: any) => request<any>('/activities', { method: 'POST', body: JSON.stringify(data) }),
  updateActivity: (id: string, data: any) => request<any>(`/activities/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  deleteActivity: (id: string) => request<any>(`/activities/${id}`, { method: 'DELETE' }),
  getListingTraceability: (listingId: string) => request<any>(`/listings/${listingId}/traceability`),
  getNaLamKIManifest: () => request<any>('/activities/standards/nalamki-manifest'),

  // Farmer Digital Profile, My Fields, Crop Records & Kisan Points
  getFarmerProfile: (userId?: string) => 
    request<{ success: boolean; profile: FarmerDigitalProfile }>(`/farmer/profile${userId ? `?userId=${userId}` : ''}`),
  updateFarmerProfile: (data: Partial<FarmerDigitalProfile>) => 
    request<{ success: boolean; profile: FarmerDigitalProfile }>('/farmer/profile', { method: 'PUT', body: JSON.stringify(data) }),
  getFarmerFields: (userId?: string) => 
    request<{ success: boolean; fields: FarmerField[] }>(`/farmer/fields${userId ? `?userId=${userId}` : ''}`),
  addFarmerField: (data: Partial<FarmerField>) => 
    request<{ success: boolean; field: FarmerField }>('/farmer/fields', { method: 'POST', body: JSON.stringify(data) }),
  updateFarmerField: (id: string, data: Partial<FarmerField>) => 
    request<{ success: boolean; field: FarmerField }>(`/farmer/fields/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteFarmerField: (id: string) => 
    request<{ success: boolean; deletedId: string }>(`/farmer/fields/${id}`, { method: 'DELETE' }),
  getFarmerCropRecords: (userId?: string) => 
    request<{ success: boolean; crops: FarmerCropRecord[] }>(`/farmer/crops${userId ? `?userId=${userId}` : ''}`),
  addFarmerCropRecord: (data: Partial<FarmerCropRecord>) => 
    request<{ success: boolean; crop: FarmerCropRecord }>('/farmer/crops', { method: 'POST', body: JSON.stringify(data) }),
  updateFarmerCropRecord: (id: string, data: Partial<FarmerCropRecord>) => 
    request<{ success: boolean; crop: FarmerCropRecord }>(`/farmer/crops/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteFarmerCropRecord: (id: string) => 
    request<{ success: boolean; deletedId: string }>(`/farmer/crops/${id}`, { method: 'DELETE' }),
  getFarmerPoints: (userId?: string) => 
    request<{ success: boolean; balance: number; ledger: KisanPointsLedgerEntry[]; rules: any }>(`/farmer/points${userId ? `?userId=${userId}` : ''}`),
  getFarmerSales: (userId?: string) => 
    request<{ success: boolean; trust: FarmerTrustMetrics; sales: any[]; totalCount: number }>(`/farmer/sales${userId ? `?userId=${userId}` : ''}`),

  // Escrow & Payment Transactions Ledger
  getOrderPayments: (orderId: string) => request<any[]>(`/orders/${orderId}/payments`),
  createOrderPayment: (orderId: string, data: any) => 
    request<any>(`/orders/${orderId}/payments`, { method: 'POST', body: JSON.stringify(data) }),

  // Digital Weighbridge & Quality Inspection Slips
  getOrderInspection: (orderId: string) => request<any[]>(`/orders/${orderId}/inspection`),
  createInspectionSlip: (orderId: string, data: any) => 
    request<any>(`/orders/${orderId}/inspection`, { method: 'POST', body: JSON.stringify(data) })
};

export interface MandiLocationState {
  id: number;
  state_name: string;
  districts: string[];
}

export interface MandiPriceRecord {
  id: string;
  state: string;
  district: string;
  market: string;
  commodity: string;
  variety: string;
  group?: string;
  minPrice: number;
  maxPrice: number;
  modalPrice: number;
  minPricePerKg?: string;
  modalPricePerKg: string;
  maxPricePerKg?: string;
  unit: string;
  arrivals?: number | null;
  arrivalsUnit?: string;
  arrivalDate: string;
  source: string;
}

export interface MandiCommoditySummary {
  commodity: string;
  group: string;
  avgModalPrice: number;
  avgPricePerKg: string;
  priceRange: string;
  lowestPrice: number;
  highestPrice: number;
  reportingMandisCount: number;
  totalArrivals?: number | null;
  arrivalsUnit?: string;
}

export interface MandiPricesResponse {
  success: boolean;
  source: string;
  resourceId?: string;
  reportDate: string;
  lastChecked?: string;
  cacheStatus?: 'HIT' | 'MISS' | 'BYPASS' | 'CACHED_SNAPSHOT';
  cacheAgeSeconds?: number;
  apiDurationMs?: number;
  isOfflineSnapshot?: boolean;
  snapshotUpdatedAt?: string;
  state: string;
  district: string;
  commodity?: string;
  totalRecords: number;
  distinctCommoditiesCount: number;
  commoditySummaries: MandiCommoditySummary[];
  records: MandiPriceRecord[];
  lastUpdated: string;
  error?: string;
  message?: string;
}

export interface MlForecastResponse {
  success: boolean;
  available?: boolean;
  freshness?: string;
  price_source?: string;
  age_days?: number;
  reason?: string;
  message?: string;
  model_version?: string;
  canonical_market?: string;
  commodity?: string;
  district?: string;
  as_of_date?: string;
  current_price?: number;
  last_observed_price?: number;
  district_fresh_alternative?: {
    canonical_market: string;
    commodity: string;
    district?: string;
    as_of_date?: string;
    current_price?: number;
  };
  active_commodities_in_market?: string[];
  predicted_price_t7?: number;
  predicted_price_t30?: number;
  pct_change_t7?: number;
  pct_change_t30?: number;
  arrival_shock_ratio?: number | null;
  normalized_arrival_per_market?: number | null;
  official_msp?: number | null;
  price_to_msp_ratio?: number | null;
  signal?: 'SELL_NOW' | 'HOLD' | 'CRASH_WARNING';
}

export interface HourlyWeatherPoint {
  time: string;
  hour: string;
  temperature: number;
  humidity: number;
  rainProbability: number;
  precipitationMm: number;
  windSpeedKmh: number;
  condition: string;
  conditionEn: string;
  icon: string;
  weatherCode: number;
}

export interface DailyWeatherPoint {
  date: string;
  dayName: string;
  dayNameEn: string;
  maxTemp: number;
  minTemp: number;
  precipitationMm: number;
  rainProbability: number;
  windSpeedKmh: number;
  condition: string;
  conditionEn: string;
  icon: string;
  weatherCode: number;
}

export interface FarmWeatherAdvisory {
  id: string;
  category: string;
  status: 'success' | 'warning' | 'danger' | 'info';
  badge: string;
  title: string;
  recommendation: string;
  recommendationEn: string;
}

export interface FarmWeatherResponse {
  success: boolean;
  source: string;
  isStale: boolean;
  staleReason?: string;
  coordinates: { lat: number; lon: number };
  fetchedAt: string;
  current: {
    temperature: number;
    apparentTemperature: number;
    humidity: number;
    windSpeedKmh: number;
    precipitationMm: number;
    pressureHpa: number;
    soilMoisture: number;
    condition: string;
    conditionEn: string;
    icon: string;
    weatherCode: number;
    time: string;
  };
  hourly24: HourlyWeatherPoint[];
  daily7: DailyWeatherPoint[];
  advisories: FarmWeatherAdvisory[];
  disclaimer: string;
}

export interface ApiLocationResult {
  village?: string;
  district: string;
  state: string;
  country: string;
  displayName: string;
  coords: { lat: number; lon: number };
  source?: string;
}

export interface ApiLocationResponse {
  success: boolean;
  location: ApiLocationResult;
}
