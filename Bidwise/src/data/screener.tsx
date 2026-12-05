import { useState, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { getTender } from '../fixtures/tenders';
import {
  ForYouItem,
  ScreenerFilters,
  ScreenerLimits,
  ScreenerRule,
  screenerApi,
} from '../lib/screener';

// "Tenders for you" (Tender Screener) for the screens: live from the server, demo on
// sample data. Exposed through the Bid Agent source (data/bidAgent.tsx).

export type ForYou = {
  enabled: boolean;
  loading: boolean;
  error: string | null;
  items: ForYouItem[];
  dismiss: (item: ForYouItem, undo?: boolean) => Promise<void>;
  refresh: () => void;
};

export type ScreenerSettings = {
  loading: boolean;
  error: string | null;
  canEdit: boolean;
  filters: ScreenerFilters;
  instructions: string;
  savePrefs: (filters: ScreenerFilters, instructions: string) => Promise<void>;
  limits: ScreenerLimits;
  saveLimits: (limits: ScreenerLimits) => Promise<void>;
  rules: ScreenerRule[];
  overrides: ScreenerRule[];
};

export type ScreenerSource = {
  useForYou: (verdicts: string[], includeDismissed?: boolean) => ForYou;
  useScreenerSettings: () => ScreenerSettings;
};

// ------------------------------------------------------------------ live
function useLiveForYou(verdicts: string[], includeDismissed = false): ForYou {
  const qc = useQueryClient();
  const verdict = verdicts.join(',');
  const q = useQuery({
    queryKey: ['forYou', verdict, includeDismissed],
    queryFn: () => screenerApi.results(verdict, 0, includeDismissed),
    staleTime: 60 * 1000,
  });
  return {
    enabled: q.data?.enabled ?? false,
    loading: q.isLoading,
    error: q.error ? (q.error as Error).message : null,
    items: q.data?.items ?? [],
    dismiss: async (item, undo = false) => {
      await screenerApi.dismiss(item.tender_db_id, undo);
      qc.invalidateQueries({ queryKey: ['forYou'] });
    },
    refresh: () => qc.invalidateQueries({ queryKey: ['forYou'] }),
  };
}

function useLiveScreenerSettings(): ScreenerSettings {
  const qc = useQueryClient();
  const prefs = useQuery({
    queryKey: ['screenerPrefs'],
    queryFn: screenerApi.prefs,
  });
  const limits = useQuery({
    queryKey: ['screenerLimits'],
    queryFn: screenerApi.limits,
  });
  const rules = useQuery({
    queryKey: ['screenerRules'],
    queryFn: screenerApi.rules,
  });
  const err = prefs.error || limits.error || rules.error;
  return {
    loading: prefs.isLoading || limits.isLoading || rules.isLoading,
    error: err ? (err as Error).message : null,
    canEdit: limits.data?.can_edit ?? false,
    filters: prefs.data?.filters ?? {},
    instructions: prefs.data?.instructions ?? '',
    savePrefs: async (filters, instructions) => {
      qc.setQueryData(
        ['screenerPrefs'],
        await screenerApi.savePrefs(filters, instructions),
      );
      qc.invalidateQueries({ queryKey: ['forYou'] });
    },
    limits: limits.data?.limits ?? {},
    saveLimits: async l => {
      qc.setQueryData(['screenerLimits'], await screenerApi.saveLimits(l));
    },
    rules: rules.data?.rules ?? [],
    overrides: rules.data?.overrides ?? [],
  };
}

export const liveScreener: ScreenerSource = {
  useForYou: useLiveForYou,
  useScreenerSettings: useLiveScreenerSettings,
};

// ------------------------------------------------------------------ demo
const DEMO_RULE: ScreenerRule = {
  id: 1,
  scope: 'global',
  dept_key: 'public-works-department',
  dept_name: 'Public Works Department',
  work_type: 'road',
  similar: {
    tiers: [
      { count: 1, pct: 60 },
      { count: 2, pct: 40 },
      { count: 3, pct: 30 },
    ],
  },
  turnover: { basis: 'avg', pct: 30, years: 5 },
  agree: 4,
  samples: 5,
};

function demoItem(
  id: string,
  n: number,
  verdict: ForYouItem['verdict'],
  valueCr: number,
  workType: string,
  reasons: string[],
): ForYouItem {
  const t = getTender(id);
  return {
    tender_db_id: n,
    id: n,
    tender_id: id,
    title: t?.title ?? id,
    organization: t?.org ?? '',
    location: t?.location,
    closing_date: t?.closing,
    verdict,
    interest: 'yes',
    value_cr: valueCr,
    max_value_cr: 150,
    work_type: workType,
    work_type_source: 'keywords',
    reasons,
    dismissed: 0,
    evaluated_at: 1793800000 + n,
  };
}

const DEMO_ITEMS: ForYouItem[] = [
  demoItem('2024_PWD_1043567_1', 1, 'eligible', 42.8, 'road', [
    'Roads: we qualify up to ₹150 Cr; this tender is ₹42.80 Cr.',
    'Similar works: up to ₹150 Cr (1 similar work of 60%).',
    'Turnover: up to ₹200 Cr (average turnover of 5 years ≥ 30%).',
  ]),
  demoItem('2024_PWD_1041902_1', 2, 'borderline', 158, 'bridge', [
    'Bridges: we qualify up to ₹150 Cr; this tender is ₹158 Cr.',
    'Similar works: up to ₹150 Cr (2 similar works of 40%).',
  ]),
  demoItem('MJP/2024/WS/318', 3, 'check_rules', 31.5, 'water_supply', [
    'No approved rule yet for Maharashtra Jeevan Pradhikaran · Water supply.',
  ]),
];

let demoDismissed = new Set<number>();
const listeners = new Set<() => void>();
let demoVersion = 0;
const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};

function useDemoForYou(verdicts: string[], includeDismissed = false): ForYou {
  useSyncExternalStore(subscribe, () => demoVersion);
  return {
    enabled: true,
    loading: false,
    error: null,
    items: DEMO_ITEMS.filter(i => verdicts.includes(i.verdict))
      .filter(i => includeDismissed || !demoDismissed.has(i.tender_db_id))
      .map(i => ({
        ...i,
        dismissed: demoDismissed.has(i.tender_db_id) ? 1 : 0,
      })),
    dismiss: async (item, undo = false) => {
      demoDismissed = new Set(demoDismissed);
      if (undo) demoDismissed.delete(item.tender_db_id);
      else demoDismissed.add(item.tender_db_id);
      demoVersion += 1;
      listeners.forEach(fn => fn());
    },
    refresh: () => {},
  };
}

function useDemoScreenerSettings(): ScreenerSettings {
  const [filters, setFilters] = useState<ScreenerFilters>({
    value_min_cr: 5,
    work_types: ['road', 'bridge'],
  });
  const [instructions, setInstructions] = useState(
    'Road and bridge works in Konkan and Mumbai.',
  );
  const [limits, setLimits] = useState<ScreenerLimits>({
    turnover: { avg_5y_cr: 60 },
    works: { road: [90, 60, 40], bridge: [80, 60, 45] },
  });
  return {
    loading: false,
    error: null,
    canEdit: true,
    filters,
    instructions,
    savePrefs: async (f, i) => {
      setFilters(f);
      setInstructions(i);
    },
    limits,
    saveLimits: async l => setLimits(l),
    rules: [DEMO_RULE],
    overrides: [],
  };
}

export const demoScreener: ScreenerSource = {
  useForYou: useDemoForYou,
  useScreenerSettings: useDemoScreenerSettings,
};
