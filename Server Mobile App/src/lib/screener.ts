import type { Tone } from '../theme';
import type {
  RuleStatus,
  ScreenerRule,
  ScreenerVerdict,
  SimilarTier,
  TrainingStatus,
  WorkType,
} from './types';

// Labels and formats from the desktop's Tender Screener tab (WT_LABEL,
// tiersText, turnoverText, parseTiers in Server UI/BidManagerControl.jsx).

export const WT_LABEL: Record<WorkType, string> = {
  building: 'Buildings',
  road: 'Roads',
  bridge: 'Bridges',
  metro: 'Metro',
  water_supply: 'Water supply',
  drainage: 'Drainage',
  electrical: 'Electrical',
  mechanical: 'Mechanical',
  marine: 'Marine',
  railway: 'Railway',
  other: 'Other',
};

export const workTypeLabel = (w: string | null | undefined) =>
  w ? WT_LABEL[w as WorkType] ?? w : '—';

export const RULE_STATUSES: { value: RuleStatus; label: string }[] = [
  { value: 'proposed', label: 'Proposed' },
  { value: 'changed', label: 'Changed?' },
  { value: 'varies', label: 'Varies' },
  { value: 'approved', label: 'Approved' },
  { value: 'rejected', label: 'Rejected' },
];

export const RULE_TONE: Record<RuleStatus, Tone> = {
  proposed: 'info',
  changed: 'warn',
  varies: 'warn',
  approved: 'ok',
  rejected: 'bad',
};

export const VERDICT_LABEL: Record<ScreenerVerdict, string> = {
  eligible: 'Eligible',
  borderline: 'Borderline',
  not_eligible: 'Not eligible',
  check_rules: 'Check rules',
  check_limits: 'Check limits',
  value_unknown: 'Value unknown',
};

export const VERDICT_TONE: Record<ScreenerVerdict, Tone> = {
  eligible: 'ok',
  borderline: 'warn',
  not_eligible: 'bad',
  check_rules: 'neutral',
  check_limits: 'neutral',
  value_unknown: 'neutral',
};

export const TRAINING_TONE: Record<TrainingStatus, Tone> = {
  queued: 'warn',
  reading: 'info',
  read: 'ok',
  failed: 'bad',
};

/** "1×60% · 2×40% · 3×30%" */
export const tiersText = (tiers: SimilarTier[] | undefined) =>
  (tiers || []).map(t => `${t.count}×${t.pct}%`).join(' · ') || '—';

/** "Avg 5 yrs ≥ 30%" / "Fixed ₹2 Cr" */
export function turnoverText(r: Pick<ScreenerRule, 'turnover'>): string {
  const t = r.turnover || {};
  if (!t.basis) return '—';
  if (t.basis === 'fixed') return `Fixed ₹${t.amount_cr} Cr (avg ${t.years || 5} yrs)`;
  return `${t.basis === 'avg' ? 'Avg' : 'Total'} ${t.years || 5} yrs ≥ ${t.pct}%`;
}

/** "1x60, 2x40" → tiers; unreadable parts are dropped. */
export function parseTiers(text: string): SimilarTier[] {
  return text
    .split(/[,/]/)
    .map(x => x.trim())
    .filter(Boolean)
    .map(x => {
      const m = x.match(/(\d+)\s*[x×*]\s*(\d+(?:\.\d+)?)/i);
      return m ? { count: Number(m[1]), pct: Number(m[2]) } : null;
    })
    .filter((x): x is SimilarTier => x !== null);
}

export const tiersInput = (tiers: SimilarTier[] | undefined) =>
  (tiers || []).map(t => `${t.count}x${t.pct}`).join(', ');

export const crore = (v: number | null | undefined) => (v != null ? `₹${v} Cr` : '—');
