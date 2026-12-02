import React, { useState, useEffect } from 'react';
import { 
  AlertCircle, 
  ShieldCheck, 
  X, 
  Info, 
  Calendar, 
  Building2, 
  ChevronRight,
  TrendingDown
} from 'lucide-react';
import { 
  getPortalGapDisclaimerContent, 
  hasPortalGapDisclaimer, 
  PortalGapDisclaimerContent 
} from '../config/mandiMarketGovernance';

export interface MandiPortalGapDisclaimerProps {
  marketName: string;
  lang?: 'hi' | 'en';
  compact?: boolean;
  className?: string;
  onDismiss?: () => void;
}

export const MandiPortalGapDisclaimer: React.FC<MandiPortalGapDisclaimerProps> = ({
  marketName,
  lang = 'hi',
  compact = false,
  className = '',
  onDismiss
}) => {
  const [isDismissed, setIsDismissed] = useState<boolean>(false);
  const [showFullDetails, setShowFullDetails] = useState<boolean>(false);

  // Check if this market has a disclaimer flag
  const isFlagged = hasPortalGapDisclaimer(marketName);
  const content: PortalGapDisclaimerContent | null = getPortalGapDisclaimerContent(marketName, lang);

  // Check local session dismissal
  useEffect(() => {
    if (!marketName) return;
    const dismissedKey = `kisan_mandi_gap_dismissed_${marketName.trim().toLowerCase()}`;
    const dismissed = sessionStorage.getItem(dismissedKey);
    if (dismissed === 'true') {
      setIsDismissed(true);
    } else {
      setIsDismissed(false);
    }
  }, [marketName]);

  const handleDismiss = () => {
    setIsDismissed(true);
    if (marketName) {
      sessionStorage.setItem(`kisan_mandi_gap_dismissed_${marketName.trim().toLowerCase()}`, 'true');
    }
    if (onDismiss) {
      onDismiss();
    }
  };

  if (!isFlagged || !content || isDismissed) {
    return null;
  }

  const isHindi = lang === 'hi';

  // Compact variant (suitable for table headers or card tops)
  if (compact) {
    return (
      <div className={`p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-900 text-xs flex items-center justify-between gap-3 ${className}`}>
        <div className="flex items-center gap-2 min-w-0">
          <Info className="h-4 w-4 text-amber-600 shrink-0" />
          <span className="font-bold truncate text-slate-900">
            {isHindi ? 'पोर्टल माइग्रेशन सूचना:' : 'Portal Migration Notice:'}
          </span>
          <span className="text-slate-600 truncate text-[11px]">
            {isHindi 
              ? `${content.marketName} मंडी में Agmarknet 2.0 अपग्रेड के कारण ~${content.gapDays} दिन का सरकारी अंतराल (NA) दर्ज है।` 
              : `~${content.gapDays}-day reporting hiatus (NA) during Agmarknet 2.0 upgrade.`}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            onClick={() => setShowFullDetails(true)}
            className="text-[11px] font-bold text-emerald-700 hover:text-emerald-800 underline cursor-pointer"
          >
            {isHindi ? 'विवरण' : 'Details'}
          </button>
          <button
            onClick={handleDismiss}
            className="p-1 rounded-md text-slate-400 hover:text-slate-600 hover:bg-slate-200/50 cursor-pointer"
            aria-label="Dismiss disclaimer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    );
  }

  // Full Banner Variant
  return (
    <div className={`rounded-2xl bg-gradient-to-r from-amber-50 via-emerald-50/40 to-slate-50 border border-amber-300/80 p-4 sm:p-5 shadow-xs relative overflow-hidden text-slate-800 ${className}`}>
      {/* Decorative accent bar */}
      <div className="absolute top-0 left-0 bottom-0 w-1.5 bg-gradient-to-b from-amber-500 to-emerald-600" />

      <div className="flex items-start justify-between gap-3 pl-1">
        <div className="flex items-start gap-3">
          <div className="h-9 w-9 rounded-xl bg-amber-100 text-amber-800 border border-amber-200 flex items-center justify-center shrink-0 mt-0.5">
            <AlertCircle className="h-5 w-5 text-amber-700" />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="font-black text-sm text-slate-900 tracking-tight flex items-center gap-1.5">
                <Building2 className="h-4 w-4 text-emerald-700" />
                {content.title}
              </span>
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-extrabold bg-emerald-100 text-emerald-800 border border-emerald-300">
                <ShieldCheck className="h-3 w-3 text-emerald-700" />
                {content.policyBadge}
              </span>
            </div>

            <p className="text-xs text-slate-700 font-medium leading-relaxed">
              {content.subtitle}
            </p>

            <p className="text-xs text-slate-600 leading-relaxed pt-0.5">
              {content.message}
            </p>

            {/* Expandable Technical Context */}
            {showFullDetails ? (
              <div className="mt-3 pt-3 border-t border-amber-200/60 text-[11px] text-slate-600 space-y-1.5 bg-white/80 p-3 rounded-xl border border-slate-200">
                <div className="font-bold text-slate-800 flex items-center gap-1">
                  <Info className="h-3.5 w-3.5 text-emerald-600" />
                  <span>{isHindi ? 'तकनीकी डेटा अखंडता नियम (Zero-Imputation Policy):' : 'Technical Data Integrity Standards:'}</span>
                </div>
                <ul className="list-disc list-inside space-y-1 text-slate-600 pl-1">
                  <li>
                    {isHindi
                      ? `केंद्रीय Agmarknet 2.0 कटओवर के दौरान ${content.marketName} मंडी की पुरानी फ़ीड अक्टूबर 2025 में समाप्त हुई और 21 फरवरी 2026 को आधिकारिक APMC फ़ीड पुनः शुरू हुई।`
                      : `Pre-APMC feed ended late Oct 2025; live feed resumed on 2026-02-21 under unified Agmarknet 2.0 APMC nomenclature.`}
                  </li>
                  <li>
                    {isHindi
                      ? `KisanOS इस समयावधि में न तो पिछले भावों को आगे खींचता है (Forward-Fill = 0) और न ही कोई कृत्रिम भाव उत्पन्न करता है।`
                      : `Zero forward-fill or synthetic interpolation across the gap. Missing observations remain genuine NA.`}
                  </li>
                  <li>
                    {content.chartNote}
                  </li>
                </ul>
                <button
                  onClick={() => setShowFullDetails(false)}
                  className="text-xs font-bold text-emerald-700 hover:underline pt-1 inline-block cursor-pointer"
                >
                  {isHindi ? 'संक्षेप में देखें' : 'Show less'}
                </button>
              </div>
            ) : (
              <div className="pt-1 flex items-center gap-3">
                <span className="text-[11px] text-slate-500 italic">
                  {content.chartNote}
                </span>
                <button
                  onClick={() => setShowFullDetails(true)}
                  className="text-[11px] font-bold text-emerald-700 hover:text-emerald-900 underline flex items-center gap-0.5 cursor-pointer"
                >
                  <span>{isHindi ? 'विस्तृत तकनीकी कारण' : 'Technical Details'}</span>
                  <ChevronRight className="h-3 w-3" />
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Dismiss Button */}
        <button
          onClick={handleDismiss}
          className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition-colors shrink-0 cursor-pointer"
          title={isHindi ? 'सूचना बंद करें' : 'Dismiss notice'}
          aria-label="Close disclaimer banner"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
};
