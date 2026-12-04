import { request } from './http';

// Tender Screener ("Tenders for you"): the server picks tenders per user from the
// scraped data, by the department rulebook (similar works and turnover as % of the
// tender value) against the organisation's limits, then the user's interests.
// Server: bid_agent/screener_routes.py, routes /client/screener/*.

export type Verdict =
  | 'eligible'
  | 'borderline'
  | 'not_eligible'
  | 'check_rules'
  | 'check_limits'
  | 'value_unknown';

export type ForYouItem = {
  tender_db_id: number;
  id: number;
  tender_id: string;
  title: string;
  organization: string;
  location?: string;
  closing_date?: string;
  tender_value?: string;
  verdict: Verdict;
  interest: string;
  value_cr: number | null;
  max_value_cr: number | null;
  work_type: string;
  work_type_source?: string;
  reasons: string[];
  dismissed: number;
  evaluated_at: number;
};

export type ScreenerFilters = {
  value_min_cr?: number | null;
  value_max_cr?: number | null;
  work_types?: string[];
  locations?: string[];
  departments_include?: string[];
  departments_exclude?: string[];
};

export type ScreenerLimits = {
  turnover?: {
    avg_5y_cr?: number | null;
    avg_3y_cr?: number | null;
    total_5y_cr?: number | null;
    total_3y_cr?: number | null;
  };
  works?: Record<string, number[]>;
};

export type ScreenerRule = {
  id: number;
  scope: string;
  dept_key: string;
  dept_name: string;
  work_type: string;
  similar: { tiers?: { count: number; pct: number }[] };
  turnover: {
    basis?: string;
    pct?: number;
    years?: number;
    amount_cr?: number;
  };
  agree: number;
  samples: number;
};

export const WORK_TYPE_LABELS: Record<string, string> = {
  building: 'Buildings',
  road: 'Roads',
  bridge: 'Bridges',
  metro: 'Metro',
  water_supply: 'Water supply',
  drainage: 'Drainage / sewerage',
  electrical: 'Electrical',
  mechanical: 'Mechanical',
  marine: 'Marine',
  railway: 'Railway',
  other: 'Other works',
};
export const WORK_TYPES = Object.keys(WORK_TYPE_LABELS);

export const VERDICT_LABELS: Record<Verdict, string> = {
  eligible: 'Eligible',
  borderline: 'Borderline',
  check_rules: 'Check rules',
  check_limits: 'Enter limits',
  value_unknown: 'Value not stated',
  not_eligible: 'Not eligible',
};

export const crores = (v: number | null | undefined) =>
  v == null
    ? '—'
    : `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 })} Cr`;

export const tiersText = (r: Pick<ScreenerRule, 'similar'>) =>
  (r.similar?.tiers ?? []).map(t => `${t.count}×${t.pct}%`).join(' / ') || '—';

export const turnoverText = (t: ScreenerRule['turnover'] = {}) =>
  !t.basis
    ? '—'
    : t.basis === 'fixed'
    ? `₹${t.amount_cr} Cr`
    : `${t.basis === 'avg' ? 'avg' : 'total'} ${t.years || 5}y ≥ ${t.pct}%`;

export const screenerApi = {
  status: () =>
    request<{
      enabled: boolean;
      last_run?: number;
      can_edit: boolean;
      work_types: string[];
    }>('/client/screener/status'),
  results: (
    verdict = 'eligible,borderline',
    since = 0,
    includeDismissed = false,
  ) =>
    request<{ enabled: boolean; items: ForYouItem[]; now?: number }>(
      `/client/screener/results?verdict=${encodeURIComponent(
        verdict,
      )}&since=${since}&include_dismissed=${includeDismissed}`,
    ),
  dismiss: (tenderDbId: number, undo = false) =>
    request(
      `/client/screener/results/${Number(tenderDbId)}/dismiss?undo=${undo}`,
      { method: 'POST' },
    ),
  prefs: () =>
    request<{ filters: ScreenerFilters; instructions: string }>(
      '/client/screener/prefs',
    ),
  savePrefs: (filters: ScreenerFilters, instructions: string) =>
    request<{ filters: ScreenerFilters; instructions: string }>(
      '/client/screener/prefs',
      {
        method: 'PUT',
        body: { filters, instructions },
      },
    ),
  limits: () =>
    request<{ limits: ScreenerLimits; can_edit: boolean }>(
      '/client/screener/limits',
    ),
  saveLimits: (limits: ScreenerLimits) =>
    request<{ limits: ScreenerLimits; can_edit: boolean }>(
      '/client/screener/limits',
      { method: 'PUT', body: limits },
    ),
  rules: () =>
    request<{
      rules: ScreenerRule[];
      overrides: ScreenerRule[];
      can_edit: boolean;
    }>('/client/screener/rules'),
};
