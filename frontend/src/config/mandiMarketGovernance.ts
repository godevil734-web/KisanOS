/**
 * Mandi Market Governance & Portal Migration Metadata
 * Step 2.4 Frozen Alias Governance Integration
 *
 * Exposes canonical market identities, hiatus gap lengths, and farmer-facing
 * portal migration disclaimers for Uttar Pradesh APMC mandis.
 */

import aliasDictionaryData from '../data/step2_4_alias_dictionary.json';

export interface MandiMarketGovernanceMetadata {
  canonical_market: string;
  raw_alias: string;
  raw_market_late: string;
  district: string;
  gap_days: number;
  is_long_gap_hub: boolean;
  ui_portal_gap_disclaimer: boolean;
  pair_id: string;
}

export interface PortalGapDisclaimerContent {
  marketName: string;
  district: string;
  gapDays: number;
  title: string;
  subtitle: string;
  message: string;
  policyBadge: string;
  chartNote: string;
}

// Pre-index records for O(1) lookups
const lookupMap = new Map<string, MandiMarketGovernanceMetadata>();
const canonicalMap = new Map<string, MandiMarketGovernanceMetadata>();

const approvedPairs: MandiMarketGovernanceMetadata[] = (aliasDictionaryData as any).approved_pairs || [];

// Populate lookup indices (canonical_market, raw_alias, raw_market_late, lowercase variations)
approvedPairs.forEach((pair) => {
  canonicalMap.set(pair.canonical_market.toLowerCase(), pair);
  lookupMap.set(pair.canonical_market.toLowerCase(), pair);
  lookupMap.set(pair.raw_alias.toLowerCase(), pair);
  lookupMap.set(pair.raw_market_late.toLowerCase(), pair);

  // Strip "APMC" suffix for flexible fuzzy lookup
  const cleanEarly = pair.raw_alias.replace(/\s+APMC$/i, '').trim().toLowerCase();
  const cleanLate = pair.raw_market_late.replace(/\s+APMC$/i, '').trim().toLowerCase();
  if (!lookupMap.has(cleanEarly)) lookupMap.set(cleanEarly, pair);
  if (!lookupMap.has(cleanLate)) lookupMap.set(cleanLate, pair);
});

/**
 * Retrieve governance metadata by market name or canonical ID
 */
export function getMarketGovernance(marketNameOrId: string | null | undefined): MandiMarketGovernanceMetadata | null {
  if (!marketNameOrId) return null;
  const key = marketNameOrId.trim().toLowerCase();
  return lookupMap.get(key) || null;
}

/**
 * Check if market is one of the promoted Tier-1 long-gap hubs
 */
export function isLongGapHub(marketNameOrId: string | null | undefined): boolean {
  const meta = getMarketGovernance(marketNameOrId);
  return meta ? meta.is_long_gap_hub : false;
}

/**
 * Check if market requires the portal gap disclaimer banner
 */
export function hasPortalGapDisclaimer(marketNameOrId: string | null | undefined): boolean {
  const meta = getMarketGovernance(marketNameOrId);
  return meta ? meta.ui_portal_gap_disclaimer : false;
}

/**
 * Get farmer-friendly bilingual disclaimer copy for a specific market
 */
export function getPortalGapDisclaimerContent(
  marketNameOrId: string | null | undefined,
  lang: 'hi' | 'en' = 'hi'
): PortalGapDisclaimerContent | null {
  const meta = getMarketGovernance(marketNameOrId);
  if (!meta || !meta.ui_portal_gap_disclaimer) return null;

  const displayName = meta.raw_alias.replace(/\s+APMC$/i, '');
  const isHindi = lang === 'hi';

  if (isHindi) {
    return {
      marketName: displayName,
      district: meta.district,
      gapDays: meta.gap_days,
      title: `आधिकारिक पोर्टल माइग्रेशन सूचना (${displayName} APMC मंडी)`,
      subtitle: `Agmarknet 2.0 केंद्रीय सिस्टम अपग्रेड के कारण नवंबर 2025 से फरवरी 2026 (~${meta.gap_days} दिन) के दौरान सरकारी डेटा अपलोड स्थगित था।`,
      message: `किसानकनेक्ट की 100% डेटा-सत्यता नीति के तहत, हमने इस अंतराल में कोई भी नकली, अनुमानित या कृत्रिम (Synthetic/Forward-filled) भाव नहीं जोड़ा है। चार्ट में यह समय खाली (NA/Null) दिखेगा ताकि आपको केवल असली सरकारी भाव ही मिलें।`,
      policyBadge: '100% प्रामाणिक सरकारी डेटा • शून्य कृत्रिम भराव (Zero Synthetic Data)',
      chartNote: 'नोट: चार्ट में 7 दिन से बड़े अंतराल पर रेखा टूट जाती है (No bridging) ताकि भ्रामक रुझान न दिखे।'
    };
  }

  return {
    marketName: displayName,
    district: meta.district,
    gapDays: meta.gap_days,
    title: `Official Portal Migration Notice (${displayName} APMC)`,
    subtitle: `Government reporting pause (~${meta.gap_days} days between Nov 2025 and Feb 2026) during central Agmarknet 2.0 system rollout.`,
    message: `Under KisanOS strict data integrity governance, missing gap dates are preserved as genuine NA/null values. We never inject synthetic, forward-filled, or interpolated prices. Historical and live series are securely connected without artificial smoothing.`,
    policyBadge: '100% Authentic Government Feed • Zero Synthetic Imputation',
    chartNote: 'Note: Historical price chart lines intentionally break across gap intervals exceeding 7 days.'
  };
}

/**
 * List all Tier-1 hubs that require the portal gap disclaimer
 */
export function getTier1DisclaimerHubs(): MandiMarketGovernanceMetadata[] {
  return approvedPairs.filter((p) => p.ui_portal_gap_disclaimer);
}
