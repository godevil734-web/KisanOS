import React, { useEffect, useMemo, useState } from 'react';
import {
  Search,
  Check,
  Sprout,
  Plus,
  TrendingUp,
  ChevronRight,
  Sparkles,
  Tag,
} from 'lucide-react';

export type CommodityCategoryId =
  | 'all'
  | 'vegetables'
  | 'grains'
  | 'pulses'
  | 'oilseeds'
  | 'spices'
  | 'fruits'
  | 'commercial';

export interface CatalogCommodity {
  id: string;
  nameEn: string;
  nameHi: string;
  category: Exclude<CommodityCategoryId, 'all'>;
  icon: string;
  defaultVariety: string;
  suggestedPricePerKg: number;
  mlKey?: string;
  synonyms?: string[];
}

export const COMMODITY_CATEGORIES: {
  id: CommodityCategoryId;
  labelEn: string;
  labelHi: string;
  icon: string;
  badgeColor: string;
}[] = [
  { id: 'all', labelEn: 'All Commodities', labelHi: 'सभी फसलें', icon: '🌾', badgeColor: 'bg-[#E8F1E5] text-[#176B45]' },
  { id: 'vegetables', labelEn: 'Vegetables', labelHi: 'सब्जियाँ', icon: '🥬', badgeColor: 'bg-emerald-50 text-emerald-800' },
  { id: 'grains', labelEn: 'Grains & Cereals', labelHi: 'अनाज', icon: '🌾', badgeColor: 'bg-amber-50 text-amber-800' },
  { id: 'pulses', labelEn: 'Pulses', labelHi: 'दलहन', icon: '🫘', badgeColor: 'bg-orange-50 text-orange-800' },
  { id: 'oilseeds', labelEn: 'Oilseeds', labelHi: 'तिलहन', icon: '🌻', badgeColor: 'bg-yellow-50 text-yellow-800' },
  { id: 'spices', labelEn: 'Spices', labelHi: 'मसाले', icon: '🌶️', badgeColor: 'bg-rose-50 text-rose-800' },
  { id: 'fruits', labelEn: 'Fruits', labelHi: 'फल', icon: '🥭', badgeColor: 'bg-sky-50 text-sky-800' },
  { id: 'commercial', labelEn: 'Sweeteners & Cash', labelHi: 'गन्ना व नकदी', icon: '🎋', badgeColor: 'bg-teal-50 text-teal-800' },
];

export const COMMODITY_CATALOG: CatalogCommodity[] = [
  // Vegetables
  { id: 'Potato', nameEn: 'Potato', nameHi: 'आलू', category: 'vegetables', icon: '🥔', defaultVariety: 'Kufri Jyoti (3797)', suggestedPricePerKg: 12, mlKey: 'Potato', synonyms: ['aloo', 'alu', 'kufri'] },
  { id: 'Onion', nameEn: 'Onion', nameHi: 'प्याज', category: 'vegetables', icon: '🧅', defaultVariety: 'Nashik Red', suggestedPricePerKg: 28, mlKey: 'Onion', synonyms: ['pyaz', 'kanda'] },
  { id: 'Tomato', nameEn: 'Tomato', nameHi: 'टमाटर', category: 'vegetables', icon: '🍅', defaultVariety: 'Himsona Hybrid', suggestedPricePerKg: 20, mlKey: 'Tomato', synonyms: ['tamatar'] },
  { id: 'Garlic', nameEn: 'Garlic', nameHi: 'लहसुन', category: 'vegetables', icon: '🧄', defaultVariety: 'Desi Bold', suggestedPricePerKg: 95, mlKey: 'Garlic', synonyms: ['lahsun', 'lehsun'] },
  { id: 'Cauliflower', nameEn: 'Cauliflower', nameHi: 'फूलगोभी', category: 'vegetables', icon: '🥦', defaultVariety: 'Snowball-16', suggestedPricePerKg: 18, mlKey: 'Cauliflower', synonyms: ['phoolgobhi', 'gobhi'] },
  { id: 'Cabbage', nameEn: 'Cabbage', nameHi: 'पत्तागोभी', category: 'vegetables', icon: '🥬', defaultVariety: 'Golden Acre', suggestedPricePerKg: 14, synonyms: ['pattagobhi', 'bandgobhi'] },
  { id: 'Brinjal', nameEn: 'Brinjal', nameHi: 'बैंगन', category: 'vegetables', icon: '🍆', defaultVariety: 'Pusa Purple Round', suggestedPricePerKg: 18, mlKey: 'Brinjal', synonyms: ['baingan', 'eggplant'] },
  { id: 'Bhindi (Okra)', nameEn: "Lady's Finger (Bhindi)", nameHi: 'भिंडी', category: 'vegetables', icon: '🥒', defaultVariety: 'Arka Anamika', suggestedPricePerKg: 30, synonyms: ['okra', 'bhindi'] },
  { id: 'Cucumber (Kheera)', nameEn: 'Cucumber (Kheera)', nameHi: 'खीरा', category: 'vegetables', icon: '🥒', defaultVariety: 'Pusa Barkha', suggestedPricePerKg: 22, synonyms: ['kheera', 'kakdi'] },
  { id: 'Green Peas', nameEn: 'Green Peas (Matar)', nameHi: 'हरी मटर', category: 'vegetables', icon: '🫛', defaultVariety: 'Azad Pea-1', suggestedPricePerKg: 38, synonyms: ['matar', 'pea'] },
  { id: 'Carrot', nameEn: 'Carrot', nameHi: 'गाजर', category: 'vegetables', icon: '🥕', defaultVariety: 'Pusa Kesar', suggestedPricePerKg: 20, synonyms: ['gajar'] },
  { id: 'Capsicum', nameEn: 'Capsicum', nameHi: 'शिमला मिर्च', category: 'vegetables', icon: '🫑', defaultVariety: 'California Wonder', suggestedPricePerKg: 42, synonyms: ['shimla mirch'] },
  { id: 'Bottle Gourd (Lauki)', nameEn: 'Bottle Gourd (Lauki)', nameHi: 'लौकी', category: 'vegetables', icon: '🫛', defaultVariety: 'Pusa Naveen', suggestedPricePerKg: 16, synonyms: ['lauki', 'ghiya'] },
  { id: 'Bitter Gourd (Karela)', nameEn: 'Bitter Gourd (Karela)', nameHi: 'करेला', category: 'vegetables', icon: '🥒', defaultVariety: 'Pusa Do Mausami', suggestedPricePerKg: 32, synonyms: ['karela'] },
  { id: 'Pumpkin', nameEn: 'Pumpkin (Kaddu)', nameHi: 'कद्दू', category: 'vegetables', icon: '🎃', defaultVariety: 'Arka Chandan', suggestedPricePerKg: 14, synonyms: ['kaddu', 'sitaphal'] },

  // Grains & Cereals
  { id: 'Wheat', nameEn: 'Wheat', nameHi: 'गेहूं', category: 'grains', icon: '🌾', defaultVariety: 'Sharbati / Dara', suggestedPricePerKg: 27, mlKey: 'Wheat', synonyms: ['gehu', 'gehun', 'kanak'] },
  { id: 'Paddy(Common)', nameEn: 'Paddy (Dhan Common)', nameHi: 'धान', category: 'grains', icon: '🌾', defaultVariety: 'Sarju-52 / Common', suggestedPricePerKg: 23, mlKey: 'Paddy(Common)', synonyms: ['dhan', 'paddy'] },
  { id: 'Rice', nameEn: 'Rice', nameHi: 'चावल', category: 'grains', icon: '🍚', defaultVariety: 'Sona Masoori / Common', suggestedPricePerKg: 36, mlKey: 'Rice', synonyms: ['chawal', 'basmati'] },
  { id: 'Basmati Rice', nameEn: 'Basmati Rice / Paddy', nameHi: 'बासमती धान/चावल', category: 'grains', icon: '🍚', defaultVariety: '1509 / 1121 Steam', suggestedPricePerKg: 48, synonyms: ['1509', '1121', 'basmati'] },
  { id: 'Maize', nameEn: 'Maize (Corn)', nameHi: 'मक्का', category: 'grains', icon: '🌽', defaultVariety: 'Yellow Hybrid', suggestedPricePerKg: 24, mlKey: 'Maize', synonyms: ['makka', 'bhutta'] },
  { id: 'Bajra (Pearl Millet)', nameEn: 'Bajra (Pearl Millet)', nameHi: 'बाजरा', category: 'grains', icon: '🌾', defaultVariety: 'Desi Bold', suggestedPricePerKg: 25, synonyms: ['millet', 'bajra'] },
  { id: 'Jowar (Sorghum)', nameEn: 'Jowar (Sorghum)', nameHi: 'ज्वार', category: 'grains', icon: '🌾', defaultVariety: 'Maldandi / White', suggestedPricePerKg: 31, synonyms: ['jowar', 'sorghum'] },
  { id: 'Barley', nameEn: 'Barley (Jau)', nameHi: 'जौ', category: 'grains', icon: '🌾', defaultVariety: 'RD-2552', suggestedPricePerKg: 22, synonyms: ['jau', 'barley'] },

  // Pulses
  { id: 'Bengal Gram(Gram)(Whole)', nameEn: 'Chana (Bengal Gram)', nameHi: 'चना', category: 'pulses', icon: '🫘', defaultVariety: 'Desi Chana', suggestedPricePerKg: 62, mlKey: 'Bengal Gram(Gram)(Whole)', synonyms: ['chana', 'gram'] },
  { id: 'Arhar (Tur/Red Gram)(Whole)', nameEn: 'Arhar / Tur Dal', nameHi: 'अरहर (तूर)', category: 'pulses', icon: '🫘', defaultVariety: 'Desi Arhar', suggestedPricePerKg: 98, mlKey: 'Arhar (Tur/Red Gram)(Whole)', synonyms: ['tur', 'arhar', 'toor'] },
  { id: 'Lentil(Masur)(Whole)', nameEn: 'Masoor (Lentil)', nameHi: 'मसूर', category: 'pulses', icon: '🫘', defaultVariety: 'Masoor Bold', suggestedPricePerKg: 66, mlKey: 'Lentil(Masur)(Whole)', synonyms: ['masoor', 'masur'] },
  { id: 'Green Gram (Moong)', nameEn: 'Moong (Green Gram)', nameHi: 'मूंग', category: 'pulses', icon: '🫛', defaultVariety: 'Samrat / Summer', suggestedPricePerKg: 82, synonyms: ['moong', 'mung'] },
  { id: 'Black Gram (Urd)', nameEn: 'Urad (Black Gram)', nameHi: 'उड़द', category: 'pulses', icon: '🫘', defaultVariety: 'Desi Urad FAQ', suggestedPricePerKg: 84, synonyms: ['urad', 'urd'] },
  { id: 'Rajma', nameEn: 'Rajma (Kidney Beans)', nameHi: 'राजमा', category: 'pulses', icon: '🫘', defaultVariety: 'Chitra / Red', suggestedPricePerKg: 110, synonyms: ['rajma', 'kidney'] },

  // Oilseeds
  { id: 'Mustard', nameEn: 'Mustard (Sarson)', nameHi: 'सरसों', category: 'oilseeds', icon: '🌻', defaultVariety: 'Varuna / Yellow Sarson', suggestedPricePerKg: 62, mlKey: 'Mustard', synonyms: ['sarson', 'raya', 'lahi'] },
  { id: 'Soyabean', nameEn: 'Soyabean', nameHi: 'सोयाबीन', category: 'oilseeds', icon: '🌱', defaultVariety: 'Yellow JS-335', suggestedPricePerKg: 46, synonyms: ['soya', 'soybean'] },
  { id: 'Groundnut', nameEn: 'Groundnut (Peanut)', nameHi: 'मूंगफली', category: 'oilseeds', icon: '🥜', defaultVariety: 'Bold Pod FAQ', suggestedPricePerKg: 65, synonyms: ['moongfali', 'peanut'] },
  { id: 'Sesamum (Til)', nameEn: 'Sesame Seed (Til)', nameHi: 'तिल', category: 'oilseeds', icon: '🌰', defaultVariety: 'White Til Bold', suggestedPricePerKg: 125, synonyms: ['til', 'gingelly'] },
  { id: 'Linseed (Alsi)', nameEn: 'Linseed (Alsi)', nameHi: 'अलसी', category: 'oilseeds', icon: '🌾', defaultVariety: 'Desi Alsi', suggestedPricePerKg: 58, synonyms: ['alsi', 'flax'] },
  { id: 'Sunflower Seed', nameEn: 'Sunflower Seed', nameHi: 'सूरजमुखी', category: 'oilseeds', icon: '🌻', defaultVariety: 'Hybrid FAQ', suggestedPricePerKg: 54, synonyms: ['surajmukhi'] },

  // Spices
  { id: 'Green Chilli', nameEn: 'Green Chilli', nameHi: 'हरी मिर्च', category: 'spices', icon: '🌶️', defaultVariety: 'G4 / Teja Green', suggestedPricePerKg: 26, mlKey: 'Green Chilli', synonyms: ['mirch', 'hari mirch', 'chilli'] },
  { id: 'Dry Chillies', nameEn: 'Dry Red Chilli', nameHi: 'सूखी लाल मिर्च', category: 'spices', icon: '🌶️', defaultVariety: 'Teja / Byadgi', suggestedPricePerKg: 165, synonyms: ['lal mirch'] },
  { id: 'Turmeric', nameEn: 'Turmeric (Haldi)', nameHi: 'हल्दी', category: 'spices', icon: '🟡', defaultVariety: 'Salem / Finger', suggestedPricePerKg: 135, synonyms: ['haldi'] },
  { id: 'Ginger', nameEn: 'Ginger (Adrak)', nameHi: 'अदरक', category: 'spices', icon: '🫚', defaultVariety: 'Fresh Farm Adrak', suggestedPricePerKg: 75, synonyms: ['adrak'] },
  { id: 'Coriander Seed', nameEn: 'Coriander (Dhania)', nameHi: 'धनिया', category: 'spices', icon: '🌿', defaultVariety: 'Eagle / Badami', suggestedPricePerKg: 78, synonyms: ['dhaniya', 'dhania'] },
  { id: 'Cumin Seed (Jeera)', nameEn: 'Cumin (Jeera)', nameHi: 'जीरा', category: 'spices', icon: '🌿', defaultVariety: 'Unjha Bold', suggestedPricePerKg: 240, synonyms: ['jeera'] },
  { id: 'Fennel (Saunf)', nameEn: 'Fennel Seeds (Saunf)', nameHi: 'सौंफ', category: 'spices', icon: '🌿', defaultVariety: 'Green Bold', suggestedPricePerKg: 130, synonyms: ['saunf'] },
  { id: 'Methi Seeds', nameEn: 'Fenugreek (Methi)', nameHi: 'मेथी दाना', category: 'spices', icon: '🌿', defaultVariety: 'Yellow Bold', suggestedPricePerKg: 68, synonyms: ['methi'] },

  // Fruits
  { id: 'Mango', nameEn: 'Mango', nameHi: 'आम', category: 'fruits', icon: '🥭', defaultVariety: 'Dasheri / Langra', suggestedPricePerKg: 52, synonyms: ['aam', 'dasheri'] },
  { id: 'Banana', nameEn: 'Banana', nameHi: 'केला', category: 'fruits', icon: '🍌', defaultVariety: 'G9 Cavandish', suggestedPricePerKg: 24, mlKey: 'Banana', synonyms: ['kela', 'g9'] },
  { id: 'Apple', nameEn: 'Apple', nameHi: 'सेब', category: 'fruits', icon: '🍎', defaultVariety: 'Royal Delicious', suggestedPricePerKg: 85, mlKey: 'Apple', synonyms: ['seb'] },
  { id: 'Guava', nameEn: 'Guava (Amrood)', nameHi: 'अमरूद', category: 'fruits', icon: '🍐', defaultVariety: 'Allahabad Safeda', suggestedPricePerKg: 35, synonyms: ['amrood'] },
  { id: 'Papaya', nameEn: 'Papaya', nameHi: 'पपीता', category: 'fruits', icon: '🍈', defaultVariety: 'Red Lady', suggestedPricePerKg: 22, synonyms: ['papita'] },
  { id: 'Watermelon', nameEn: 'Watermelon (Tarbooz)', nameHi: 'तरबूज', category: 'fruits', icon: '🍉', defaultVariety: 'Sugar Baby / Kiran', suggestedPricePerKg: 14, synonyms: ['tarbooz'] },
  { id: 'Pomegranate', nameEn: 'Pomegranate (Anar)', nameHi: 'अनार', category: 'fruits', icon: '🍎', defaultVariety: 'Bhagwa Red', suggestedPricePerKg: 95, synonyms: ['anar'] },
  { id: 'Lemon', nameEn: 'Lemon (Nimbu)', nameHi: 'नींबू', category: 'fruits', icon: '🍋', defaultVariety: 'Kagzi Bold', suggestedPricePerKg: 48, synonyms: ['nimbu'] },

  // Commercial & Sweeteners
  { id: 'Sugarcane', nameEn: 'Sugarcane (Ganna)', nameHi: 'गन्ना', category: 'commercial', icon: '🎋', defaultVariety: 'Co-0238 Early', suggestedPricePerKg: 4, synonyms: ['ganna'] },
  { id: 'Gur (Jaggery)', nameEn: 'Gur (Jaggery)', nameHi: 'गुड़', category: 'commercial', icon: '🟫', defaultVariety: 'Muzaffarnagar Chaku', suggestedPricePerKg: 38, synonyms: ['gud', 'jaggery'] },
  { id: 'Cotton', nameEn: 'Cotton (Kapas)', nameHi: 'कपास', category: 'commercial', icon: '☁️', defaultVariety: 'Medium Staple', suggestedPricePerKg: 72, synonyms: ['kapas'] },
];

interface LiveBenchmark {
  medianQuintal: number;
  activeMarkets: number;
}

interface CommoditySellCatalogProps {
  mode: 'directory' | 'picker';
  lang?: 'hi' | 'hinglish' | 'en';
  selectedCrop?: string;
  customCropName?: string;
  onSelectCommodity: (commodity: CatalogCommodity) => void;
  onSelectCustomCrop?: (customName: string) => void;
}

export const CommoditySellCatalog: React.FC<CommoditySellCatalogProps> = ({
  mode,
  lang = 'en',
  selectedCrop = '',
  customCropName = '',
  onSelectCommodity,
  onSelectCustomCrop,
}) => {
  const isHi = lang === 'hi';
  const [searchQuery, setSearchQuery] = useState('');
  const [activeCategory, setActiveCategory] = useState<CommodityCategoryId>('all');
  const [showCustomInput, setShowCustomInput] = useState(selectedCrop === 'Other');
  const [customDraft, setCustomDraft] = useState(customCropName);
  const [benchmarks, setBenchmarks] = useState<Record<string, LiveBenchmark>>({});

  useEffect(() => {
    setCustomDraft(customCropName);
    if (selectedCrop === 'Other') setShowCustomInput(true);
  }, [customCropName, selectedCrop]);

  // Compute live median UP mandi modal price per commodity from the cached live_forecasts bundle
  useEffect(() => {
    let active = true;
    fetch('/data/live_forecasts.json', { cache: 'no-cache' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!active || !data?.forecasts) return;
        const grouped: Record<string, { prices: number[]; markets: Set<string> }> = {};
        for (const entry of Object.values(data.forecasts as Record<string, any>)) {
          if (!entry || entry.available === false || typeof entry.current_price !== 'number') continue;
          const crop = String(entry.commodity || '');
          if (!crop) continue;
          if (!grouped[crop]) grouped[crop] = { prices: [], markets: new Set() };
          grouped[crop].prices.push(entry.current_price);
          if (entry.canonical_market) grouped[crop].markets.add(String(entry.canonical_market));
        }
        const computed: Record<string, LiveBenchmark> = {};
        for (const [crop, info] of Object.entries(grouped)) {
          const sorted = [...info.prices].sort((a, b) => a - b);
          const mid = sorted[Math.floor(sorted.length / 2)] || 0;
          if (mid > 0) {
            computed[crop] = {
              medianQuintal: Math.round(mid),
              activeMarkets: info.markets.size,
            };
          }
        }
        setBenchmarks(computed);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { all: COMMODITY_CATALOG.length };
    for (const c of COMMODITY_CATALOG) {
      counts[c.category] = (counts[c.category] || 0) + 1;
    }
    return counts;
  }, []);

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return COMMODITY_CATALOG.filter((item) => {
      if (activeCategory !== 'all' && item.category !== activeCategory) return false;
      if (!q) return true;
      return (
        item.nameEn.toLowerCase().includes(q) ||
        item.nameHi.toLowerCase().includes(q) ||
        item.id.toLowerCase().includes(q) ||
        item.defaultVariety.toLowerCase().includes(q) ||
        (item.synonyms || []).some((s) => s.toLowerCase().includes(q))
      );
    });
  }, [activeCategory, searchQuery]);

  // Group items by category when viewing "All" without search filter (CommodityOnline /sellers style)
  const groupedSections = useMemo(() => {
    const catOrder = COMMODITY_CATEGORIES.filter((c) => c.id !== 'all');
    if (activeCategory !== 'all' || searchQuery.trim().length > 0) {
      return [
        {
          cat: COMMODITY_CATEGORIES.find((c) => c.id === activeCategory) || COMMODITY_CATEGORIES[0],
          items: filteredItems,
        },
      ].filter((g) => g.items.length > 0);
    }
    return catOrder
      .map((cat) => ({
        cat,
        items: filteredItems.filter((item) => item.category === cat.id),
      }))
      .filter((g) => g.items.length > 0);
  }, [activeCategory, searchQuery, filteredItems]);

  const isDirectory = mode === 'directory';

  return (
    <div
      className={
        isDirectory
          ? 'bg-white rounded-2xl border border-[#E5E0D5] shadow-xs p-4 sm:p-5 space-y-4'
          : 'space-y-3.5'
      }
    >
      {/* Top Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
        <div className="flex items-start gap-2.5">
          <div className="h-9 w-9 rounded-xl bg-[#E8F1E5] text-[#176B45] flex items-center justify-center shrink-0">
            <Sprout className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm sm:text-base font-black text-[#17251D]">
                {isDirectory
                  ? isHi
                    ? 'किस फसल को बेचना चाहते हैं? — श्रेणीवार मंडी डायरेक्टरी'
                    : 'Choose Commodity to Sell — Verified Seller Catalog'
                  : isHi
                  ? 'फसल चुनें (सभी श्रेणियाँ और लाइव मंडी भाव)'
                  : 'Select Your Commodity (All Agri Categories)'}
              </h3>
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-[#E8F1E5] text-[#104B35] text-[10px] font-black">
                <Sparkles className="h-3 w-3" />
                {COMMODITY_CATALOG.length}+ {isHi ? 'फसलें' : 'Commodities'}
              </span>
            </div>
            <p className="text-[11px] sm:text-xs text-[#657468] mt-0.5">
              {isDirectory
                ? isHi
                  ? 'अपनी फसल पर क्लिक करें — तुरंत मंडी भाव के साथ लिस्टिंग शुरू हो जाएगी'
                  : 'Click any commodity below to list your produce with live UP market benchmarks'
                : isHi
                ? 'सब्जियाँ, अनाज, दलहन, तिलहन, मसाले या फल खोजें या चुनें'
                : 'Search or browse Vegetables, Grains, Pulses, Oilseeds, Spices & Fruits'}
            </p>
          </div>
        </div>

        {/* Search Input */}
        <div className="relative w-full sm:w-64 shrink-0">
          <Search className="h-4 w-4 text-[#657468] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder={
              isHi
                ? 'फसल खोजें (आलू, गेहूं, सरसों, चना)...'
                : 'Search commodity (Potato, Chana, Sarson)...'
            }
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-[#D8D2C4] bg-[#FAF9F5] text-xs font-bold text-[#17251D] placeholder:text-[#657468]/75 focus:outline-none focus:border-[#176B45]"
          />
        </div>
      </div>

      {/* Horizontal Category Filter Strip (CommodityOnline /sellers style) */}
      <div className="flex items-center gap-1.5 overflow-x-auto pb-1 no-scrollbar">
        {COMMODITY_CATEGORIES.map((cat) => {
          const active = activeCategory === cat.id;
          return (
            <button
              key={cat.id}
              type="button"
              onClick={() => setActiveCategory(cat.id)}
              className={`shrink-0 px-3 py-1.5 rounded-full text-[11px] font-black transition-all flex items-center gap-1.5 border cursor-pointer min-h-[34px] ${
                active
                  ? 'bg-[#176B45] text-white border-[#176B45] shadow-2xs'
                  : 'bg-[#FAF9F5] text-[#26332C] border-[#E5E0D5] hover:border-[#37A86B]'
              }`}
            >
              <span>{cat.icon}</span>
              <span>{isHi ? cat.labelHi : cat.labelEn}</span>
              <span
                className={`px-1.5 py-0.5 rounded-full text-[9px] font-black ${
                  active ? 'bg-white/20 text-white' : 'bg-[#E5E0D5]/70 text-[#4B5850]'
                }`}
              >
                {categoryCounts[cat.id] || 0}
              </span>
            </button>
          );
        })}
      </div>

      {/* Categorized Commodity Grid */}
      <div
        className={
          isDirectory
            ? 'space-y-4'
            : 'space-y-3.5 max-h-[310px] overflow-y-auto pr-1'
        }
      >
        {groupedSections.length === 0 ? (
          <div className="p-5 rounded-xl bg-[#FAF9F5] border border-[#E5E0D5] text-center space-y-2">
            <p className="text-xs font-bold text-[#4B5850]">
              {isHi
                ? `"${searchQuery}" से मिलती-जुलती मानक फसल नहीं मिली।`
                : `No standard commodity matched "${searchQuery}".`}
            </p>
            {onSelectCustomCrop && (
              <button
                type="button"
                onClick={() => {
                  setShowCustomInput(true);
                  setCustomDraft(searchQuery.trim());
                  onSelectCustomCrop(searchQuery.trim() || 'Other');
                }}
                className="px-3.5 py-1.5 rounded-lg bg-[#176B45] text-white text-xs font-black cursor-pointer"
              >
                + {isHi ? `"${searchQuery || 'अन्य'}" जोड़ें` : `List "${searchQuery || 'Custom Commodity'}"`}
              </button>
            )}
          </div>
        ) : (
          groupedSections.map(({ cat, items }) => (
            <div key={cat.id} className="space-y-2">
              <div className="flex items-center justify-between border-b border-[#EFECE4] pb-1">
                <div className="flex items-center gap-1.5">
                  <span className="text-sm">{cat.icon}</span>
                  <h4 className="text-xs font-black uppercase tracking-wide text-[#17251D]">
                    {isHi ? cat.labelHi : cat.labelEn}
                  </h4>
                  <span className="text-[10px] font-bold text-[#657468]">
                    ({items.length})
                  </span>
                </div>
                {isDirectory && activeCategory === 'all' && cat.id !== 'all' && (
                  <button
                    type="button"
                    onClick={() => setActiveCategory(cat.id)}
                    className="text-[11px] font-bold text-[#176B45] hover:underline cursor-pointer flex items-center gap-0.5"
                  >
                    <span>{isHi ? 'सभी देखें' : 'Filter'}</span>
                    <ChevronRight className="h-3 w-3" />
                  </button>
                )}
              </div>

              <div
                className={
                  isDirectory
                    ? 'grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-2.5'
                    : 'grid grid-cols-2 sm:grid-cols-3 gap-2'
                }
              >
                {items.map((item) => {
                  const isSelected =
                    selectedCrop === item.id ||
                    (selectedCrop && item.nameEn.toLowerCase() === selectedCrop.toLowerCase());
                  const liveInfo = item.mlKey ? benchmarks[item.mlKey] : undefined;

                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => {
                        setShowCustomInput(false);
                        onSelectCommodity(item);
                      }}
                      className={`group text-left p-2.5 sm:p-3 rounded-xl border transition-all flex flex-col justify-between gap-1.5 cursor-pointer relative ${
                        isSelected
                          ? 'bg-[#E8F1E5] border-[#176B45] ring-2 ring-[#176B45]/20 shadow-xs'
                          : 'bg-white border-[#E5E0D5] hover:border-[#37A86B] hover:bg-[#FAFDF9] hover:shadow-2xs'
                      }`}
                    >
                      {isSelected && (
                        <span className="absolute top-2 right-2 h-4.5 w-4.5 rounded-full bg-[#176B45] text-white flex items-center justify-center">
                          <Check className="h-3 w-3" />
                        </span>
                      )}

                      <div className="flex items-start gap-2 pr-4">
                        <span className="text-xl sm:text-2xl leading-none shrink-0 mt-0.5">
                          {item.icon}
                        </span>
                        <div className="min-w-0">
                          <div className="text-xs font-black text-[#17251D] leading-snug truncate">
                            {isHi ? item.nameHi : item.nameEn}
                          </div>
                          <div className="text-[10px] font-semibold text-[#657468] truncate">
                            {isHi ? item.nameEn : item.nameHi}
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center justify-between gap-1 pt-1 border-t border-[#F3EFE6]">
                        {liveInfo ? (
                          <span className="inline-flex items-center gap-0.5 text-[10px] font-black text-[#176B45]">
                            <TrendingUp className="h-3 w-3 shrink-0" />
                            ₹{liveInfo.medianQuintal.toLocaleString('en-IN')}/q
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-0.5 text-[10px] font-bold text-[#657468]">
                            <Tag className="h-2.5 w-2.5 shrink-0" />
                            ~₹{item.suggestedPricePerKg}/kg
                          </span>
                        )}
                        <span className="text-[9px] font-bold text-[#315C45] bg-[#E8F1E5]/70 px-1.5 py-0.5 rounded-md group-hover:bg-[#176B45] group-hover:text-white transition-colors">
                          {isDirectory ? (isHi ? 'बेचें →' : 'Sell →') : isSelected ? '✓' : '+'}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          ))
        )}
      </div>

      {/* Custom Commodity Fallback */}
      {onSelectCustomCrop && (
        <div className="pt-1 border-t border-[#EFECE4]">
          {!showCustomInput ? (
            <button
              type="button"
              onClick={() => setShowCustomInput(true)}
              className="w-full py-2 px-3 rounded-xl border border-dashed border-[#A3D1A5] bg-[#FAFDF9] hover:bg-[#E8F1E5]/60 text-[#176B45] text-xs font-black flex items-center justify-center gap-1.5 cursor-pointer transition-colors"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>
                {isHi
                  ? 'सूची में न हो तो अन्य फसल जोड़ें (Custom Crop)'
                  : "Don't see your crop? Add Custom Commodity"}
              </span>
            </button>
          ) : (
            <div className="flex flex-col sm:flex-row gap-2 bg-[#FAF9F5] p-2.5 rounded-xl border border-[#D8D2C4]">
              <input
                type="text"
                value={customDraft}
                onChange={(e) => {
                  setCustomDraft(e.target.value);
                  onSelectCustomCrop(e.target.value);
                }}
                placeholder={
                  isHi
                    ? 'अन्य फसल का नाम लिखें (उदा. शकरकंद / Sweet Potato)'
                    : 'Enter commodity name (e.g. Sweet Potato, Makhana)'
                }
                className="flex-1 px-3 py-2 rounded-lg border border-[#D8D2C4] bg-white text-xs font-bold text-[#17251D] focus:outline-none focus:border-[#176B45]"
              />
              {isDirectory && customDraft.trim() && (
                <button
                  type="button"
                  onClick={() => onSelectCustomCrop(customDraft.trim())}
                  className="px-4 py-2 rounded-lg bg-[#176B45] text-white text-xs font-black cursor-pointer shrink-0"
                >
                  {isHi ? 'आगे बढ़ें →' : 'Sell This Crop →'}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
