import React, { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { EyeOff, Lock, Plus, RotateCcw, Save, Target, Trash2 } from 'lucide-react';
import { api } from '../lib/api';
import { cn } from '../lib/utils';
import { Spinner } from './ui/shared';

/* Tenders for you: tenders the server's Tender Screener picked for this user from
   the scraped data, by the learned rulebook (similar works and turnover as % of
   the tender value) against the organisation's limits, and the user's interests.
   No tender documents are read for this. */

export const WORK_TYPE_LABELS = {
  building: 'Buildings', road: 'Roads', bridge: 'Bridges', metro: 'Metro', water_supply: 'Water supply',
  drainage: 'Drainage / sewerage', electrical: 'Electrical', mechanical: 'Mechanical', marine: 'Marine',
  railway: 'Railway', other: 'Other works',
};
const VERDICTS = [
  { k: 'eligible', label: 'Eligible', tone: 'text-emerald-400 border-emerald-500/40 bg-emerald-500/10' },
  { k: 'borderline', label: 'Borderline', tone: 'text-amber-400 border-amber-500/40 bg-amber-500/10' },
  { k: 'check_rules', label: 'Check rules', tone: 'text-sky-400 border-sky-500/40 bg-sky-500/10' },
  { k: 'check_limits', label: 'Enter limits', tone: 'text-sky-400 border-sky-500/40 bg-sky-500/10' },
  { k: 'value_unknown', label: 'Value not stated', tone: 'text-[var(--text-muted)] border-[var(--border)]' },
  { k: 'not_eligible', label: 'Not eligible', tone: 'text-rose-400 border-rose-500/40 bg-rose-500/10' },
];
const verdictOf = (k) => VERDICTS.find((v) => v.k === k) || VERDICTS[4];
const TABS = [['matches', 'Matches'], ['interests', 'My interests'], ['limits', 'Our limits'], ['rules', 'Rulebook']];
const cr = (v) => (v == null ? '—' : `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 })} Cr`);
const tiersText = (r) => ((r?.similar?.tiers) || []).map((t) => `${t.count}×${t.pct}%`).join(' / ') || '—';
const turnoverText = (t = {}) => (!t.basis ? '—' : t.basis === 'fixed' ? `₹${t.amount_cr} Cr` : `${t.basis === 'avg' ? 'avg' : 'total'} ${t.years || 5}y ≥ ${t.pct}%`);

function openTender(item) {
  window.dispatchEvent(new CustomEvent('bm-open-tender-detail', { detail: { tenderId: item.tender_id, id: Number(item.id) || null } }));
}

export default function ForYouPage() {
  const [tab, setTab] = useState('matches');
  const status = useQuery({ queryKey: ['screener-status'], queryFn: api.getScreenerStatus });
  if (status.isLoading) return <div className="flex h-full items-center justify-center"><Spinner size={20} /></div>;
  if (status.error) return <div className="p-6 text-sm text-rose-400">{status.error.message}</div>;
  const s = status.data || {};
  return (
    <div className="h-full overflow-auto p-4 sm:p-6">
      <div className="mx-auto max-w-6xl space-y-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--accent)] text-white"><Target size={17} /></div>
          <div className="flex-1">
            <h1 className="text-lg font-semibold">Tenders for you</h1>
            <p className="text-xs text-[var(--text-muted)]">Picked from the scraped tenders by the department rulebook and your organisation's limits, then your interests. No documents are read for this.</p>
          </div>
        </div>
        {!s.enabled && (
          <div className="card p-4 text-sm text-[var(--text-muted)]">The Tender Screener is switched off on the server. You can still set your interests and limits; matches appear once it's on.</div>
        )}
        <div className="flex flex-wrap gap-1 border-b border-[var(--border)]">
          {TABS.map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)} className={cn('rounded-t-md px-3 py-1.5 text-xs', tab === k ? 'bg-[var(--surface-2)] font-semibold' : 'text-[var(--text-muted)] hover:text-[var(--text)]')}>{label}</button>
          ))}
        </div>
        {tab === 'matches' && <Matches enabled={!!s.enabled} />}
        {tab === 'interests' && <Interests workTypes={s.work_types || Object.keys(WORK_TYPE_LABELS)} />}
        {tab === 'limits' && <Limits />}
        {tab === 'rules' && <Rules workTypes={s.work_types || Object.keys(WORK_TYPE_LABELS)} />}
      </div>
    </div>
  );
}

function Matches({ enabled }) {
  const qc = useQueryClient();
  const [picked, setPicked] = useState(['eligible', 'borderline']);
  const [showHidden, setShowHidden] = useState(false);
  const verdict = picked.join(',');
  const q = useQuery({
    queryKey: ['screener-results', verdict, showHidden],
    queryFn: () => api.getScreenerResults({ verdict, includeDismissed: showHidden }),
    enabled,
  });
  if (!enabled) return null;
  const toggle = (k) => setPicked((p) => (p.includes(k) ? p.filter((x) => x !== k) : [...p, k]));
  const dismiss = async (it, undo) => {
    await api.dismissScreenerResult(it.tender_db_id, undo).catch(() => {});
    qc.invalidateQueries({ queryKey: ['screener-results'] });
  };
  const items = q.data?.items || [];
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        {VERDICTS.map((v) => (
          <button key={v.k} onClick={() => toggle(v.k)} className={cn('rounded-full border px-2.5 py-1 text-[11px]', picked.includes(v.k) ? v.tone : 'border-[var(--border)] text-[var(--text-muted)]')}>{v.label}</button>
        ))}
        <span className="flex-1" />
        <label className="flex items-center gap-1.5 text-[11px] text-[var(--text-muted)]"><input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} />Show hidden</label>
      </div>
      {q.isLoading ? <Spinner size={16} /> : q.error ? <p className="text-sm text-rose-400">{q.error.message}</p> : !items.length ? (
        <div className="card p-6 text-center text-sm text-[var(--text-muted)]">No tenders match yet. Check "Our limits" and "My interests", or include more verdicts above.</div>
      ) : (
        <div className="space-y-2">
          {items.map((it) => {
            const v = verdictOf(it.verdict);
            return (
              <div key={it.tender_db_id} className={cn('card p-3', it.dismissed && 'opacity-60')}>
                <div className="flex flex-wrap items-start gap-2">
                  <span className={cn('shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold', v.tone)}>{v.label}</span>
                  <button onClick={() => openTender(it)} className="min-w-0 flex-1 text-left">
                    <div className="text-[13px] font-medium hover:underline">{it.title}</div>
                    <div className="truncate text-[11px] text-[var(--text-muted)]">{it.tender_id} · {String(it.organization || '').split('||')[0]}{it.location ? ` · ${it.location}` : ''}</div>
                  </button>
                  <div className="text-right text-[11px] text-[var(--text-muted)]">
                    <div className="text-[12px] font-semibold text-[var(--text)]">{cr(it.value_cr)}</div>
                    <div>{WORK_TYPE_LABELS[it.work_type] || it.work_type}{it.work_type_source === 'guessed' ? ' (guessed)' : ''}</div>
                    {it.closing_date && <div>Closes {it.closing_date}</div>}
                  </div>
                </div>
                <ul className="mt-1.5 space-y-0.5 pl-1 text-[11.5px] text-[var(--text-muted)]">
                  {(it.reasons || []).slice(0, 3).map((r, i) => <li key={i}>• {r}</li>)}
                </ul>
                <div className="mt-1.5 flex gap-3 text-[11px]">
                  <button className="font-semibold text-[var(--accent)]" onClick={() => openTender(it)}>Open tender</button>
                  <button className="inline-flex items-center gap-1 text-[var(--text-muted)] hover:text-[var(--text)]" onClick={() => dismiss(it, !!it.dismissed)}>
                    {it.dismissed ? <><RotateCcw size={11} />Show again</> : <><EyeOff size={11} />Hide</>}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

const csv = (a) => (a || []).join(', ');
const fromCsv = (s) => String(s || '').split(',').map((x) => x.trim()).filter(Boolean);

function Interests({ workTypes }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ['screener-prefs'], queryFn: api.getScreenerPrefs });
  const [f, setF] = useState(null);
  const [state, setState] = useState('');
  useEffect(() => {
    if (q.data) {
      const x = q.data.filters || {};
      setF({ value_min_cr: x.value_min_cr ?? '', value_max_cr: x.value_max_cr ?? '', work_types: x.work_types || [],
        locations: csv(x.locations), departments_include: csv(x.departments_include), departments_exclude: csv(x.departments_exclude),
        instructions: q.data.instructions || '' });
    }
  }, [q.data]);
  if (q.isLoading || !f) return <Spinner size={16} />;
  const save = async () => {
    setState('saving');
    try {
      const num = (v) => (v === '' || v == null ? null : Number(v));
      await api.saveScreenerPrefs({ filters: { value_min_cr: num(f.value_min_cr), value_max_cr: num(f.value_max_cr), work_types: f.work_types,
        locations: fromCsv(f.locations), departments_include: fromCsv(f.departments_include), departments_exclude: fromCsv(f.departments_exclude) },
        instructions: f.instructions });
      qc.invalidateQueries({ queryKey: ['screener-prefs'] });
      setState('saved'); setTimeout(() => setState(''), 1800);
    } catch (e) { setState(e.message); }
  };
  const toggleWt = (w) => setF((o) => ({ ...o, work_types: o.work_types.includes(w) ? o.work_types.filter((x) => x !== w) : [...o.work_types, w] }));
  const input = (key, label, ph) => (
    <label className="block"><span className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">{label}</span>
      <input className="input-field h-8 w-full text-xs" value={f[key]} placeholder={ph} onChange={(e) => setF((o) => ({ ...o, [key]: e.target.value }))} /></label>
  );
  return (
    <div className="card max-w-3xl space-y-4 p-4">
      <p className="text-xs text-[var(--text-muted)]">Only for you. Tenders outside these are kept out of Matches (they stay in the database).</p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {input('value_min_cr', 'Minimum value (₹ Cr)', 'e.g. 10')}
        {input('value_max_cr', 'Maximum value (₹ Cr)', 'e.g. 300')}
      </div>
      <div>
        <span className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">Work types (none ticked = all)</span>
        <div className="flex flex-wrap gap-1.5">
          {workTypes.map((w) => (
            <button key={w} onClick={() => toggleWt(w)} className={cn('rounded-full border px-2.5 py-1 text-[11px]', f.work_types.includes(w) ? 'border-[var(--accent)] bg-[var(--accent)]/15 text-[var(--text)]' : 'border-[var(--border)] text-[var(--text-muted)]')}>{WORK_TYPE_LABELS[w] || w}</button>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {input('locations', 'Locations (comma separated)', 'Mumbai, Thane, Navi Mumbai')}
        {input('departments_include', 'Only these departments', 'MMRDA, BMC')}
        {input('departments_exclude', 'Never these departments', 'e.g. Railways')}
      </div>
      <label className="block"><span className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">In your own words (checked by AI for eligible and borderline tenders)</span>
        <textarea className="input-field min-h-[90px] w-full py-2 text-sm" value={f.instructions} onChange={(e) => setF((o) => ({ ...o, instructions: e.target.value }))}
          placeholder="e.g. Metro station finishing, MMI and station building works; no pure supply or maintenance contracts." /></label>
      <div className="flex items-center gap-2">
        <button className="btn-primary h-8 gap-1 text-xs" onClick={save} disabled={state === 'saving'}><Save size={12} />{state === 'saving' ? 'Saving…' : state === 'saved' ? 'Saved' : 'Save'}</button>
        {state && !['saving', 'saved'].includes(state) && <span className="text-xs text-rose-400">{state}</span>}
      </div>
    </div>
  );
}

function Limits() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ['screener-limits'], queryFn: api.getScreenerLimits });
  const [l, setL] = useState(null);
  const [state, setState] = useState('');
  useEffect(() => { if (q.data) setL(JSON.parse(JSON.stringify(q.data.limits || {}))); }, [q.data]);
  if (q.isLoading || !l) return <Spinner size={16} />;
  const canEdit = !!q.data.can_edit;
  const workTypes = q.data.work_types || Object.keys(WORK_TYPE_LABELS);
  const setTurn = (k, v) => setL((o) => ({ ...o, turnover: { ...(o.turnover || {}), [k]: v === '' ? null : Number(v) } }));
  const setWork = (w, i, v) => setL((o) => {
    const arr = [...((o.works || {})[w] || [null, null, null])];
    arr[i] = v === '' ? null : Number(v);
    return { ...o, works: { ...(o.works || {}), [w]: arr } };
  });
  const save = async () => {
    setState('saving');
    try {
      const works = Object.fromEntries(Object.entries(l.works || {}).map(([w, arr]) => [w, (arr || []).filter((x) => x != null && !Number.isNaN(x)).sort((a, b) => b - a)]).filter(([, a]) => a.length));
      await api.saveScreenerLimits({ ...l, works });
      qc.invalidateQueries({ queryKey: ['screener-limits'] });
      setState('saved'); setTimeout(() => setState(''), 1800);
    } catch (e) { setState(e.message); }
  };
  const turn = [['avg_5y_cr', 'Average turnover, last 5 years'], ['avg_3y_cr', 'Average turnover, last 3 years'], ['total_5y_cr', 'Total turnover, last 5 years'], ['total_3y_cr', 'Total turnover, last 3 years']];
  return (
    <div className="card max-w-4xl space-y-4 p-4">
      <p className="text-xs text-[var(--text-muted)]">Your organisation's figures in ₹ crore. The screener compares them with each department's rule, e.g. "1 similar work of 60%, 2 of 40% or 3 of 30% of the tender value" and "average turnover ≥ 30%". Shared by your organisation.</p>
      <div>
        <h3 className="mb-2 text-sm font-semibold">Turnover</h3>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {turn.map(([k, label]) => (
            <label key={k} className="block"><span className="mb-1 block text-[11px] font-medium text-[var(--text-muted)]">{label}</span>
              <input className="input-field h-8 w-full text-xs" type="number" readOnly={!canEdit} value={(l.turnover || {})[k] ?? ''} onChange={(e) => setTurn(k, e.target.value)} /></label>
          ))}
        </div>
      </div>
      <div>
        <h3 className="mb-1 text-sm font-semibold">Largest completed similar works (₹ Cr)</h3>
        <p className="mb-2 text-[11px] text-[var(--text-muted)]">For each type of work you do: your largest, second-largest and third-largest completed work, within the usual 7 years.</p>
        <table className="data-table text-xs">
          <thead><tr><th>Work type</th><th>Largest</th><th>2nd</th><th>3rd</th></tr></thead>
          <tbody>
            {workTypes.map((w) => (
              <tr key={w}>
                <td>{WORK_TYPE_LABELS[w] || w}</td>
                {[0, 1, 2].map((i) => (
                  <td key={i}><input className="input-field h-7 w-24 text-xs" type="number" readOnly={!canEdit} value={((l.works || {})[w] || [])[i] ?? ''} onChange={(e) => setWork(w, i, e.target.value)} /></td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canEdit ? (
        <div className="flex items-center gap-2">
          <button className="btn-primary h-8 gap-1 text-xs" onClick={save} disabled={state === 'saving'}><Save size={12} />{state === 'saving' ? 'Saving…' : state === 'saved' ? 'Saved' : 'Save limits'}</button>
          {state && !['saving', 'saved'].includes(state) && <span className="text-xs text-rose-400">{state}</span>}
        </div>
      ) : <span className="inline-flex items-center gap-1 text-xs text-[var(--text-muted)]"><Lock size={12} />Only your organisation's admins can change these.</span>}
    </div>
  );
}

function Rules({ workTypes }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ['screener-rules'], queryFn: api.getScreenerRules });
  const [form, setForm] = useState(null);
  const [err, setErr] = useState('');
  const overrides = useMemo(() => q.data?.overrides || [], [q.data]);
  if (q.isLoading) return <Spinner size={16} />;
  if (q.error) return <p className="text-sm text-rose-400">{q.error.message}</p>;
  const save = async () => {
    setErr('');
    try {
      const tiers = String(form.tiers).split(/[,/]/).map((x) => x.trim().match(/(\d+)\s*[x×*]\s*(\d+(?:\.\d+)?)/i)).filter(Boolean).map((m) => ({ count: Number(m[1]), pct: Number(m[2]) }));
      await api.saveScreenerOverride({ dept_name: form.dept_name, dept_pattern: form.dept_pattern, work_type: form.work_type,
        similar: { tiers }, turnover: { basis: form.basis, pct: Number(form.pct) || 0, years: Number(form.years) || 5 }, note: 'Our override' });
      qc.invalidateQueries({ queryKey: ['screener-rules'] }); setForm(null);
    } catch (e) { setErr(e.message); }
  };
  const del = async (id) => { await api.deleteScreenerOverride(id).catch((e) => setErr(e.message)); qc.invalidateQueries({ queryKey: ['screener-rules'] }); };
  const row = (r, own) => (
    <tr key={r.id}>
      <td>{r.dept_name || r.dept_key}{own && <span className="ml-1 text-[10px] text-[var(--accent)]">our override</span>}</td>
      <td>{WORK_TYPE_LABELS[r.work_type] || r.work_type}</td>
      <td className="font-mono">{tiersText(r)}</td>
      <td className="font-mono">{turnoverText(r.turnover)}</td>
      <td className="text-[var(--text-muted)]">{own ? '' : `${r.agree || 0}/${r.samples || 0} samples`}</td>
      <td>{own && q.data.can_edit && <button title="Remove override" onClick={() => del(r.id)} className="text-[var(--text-muted)] hover:text-rose-400"><Trash2 size={12} /></button>}</td>
    </tr>
  );
  return (
    <div className="card max-w-5xl space-y-3 p-4">
      <p className="text-xs text-[var(--text-muted)]">Usual qualification rules per department and type of work, learned from tender documents and approved on the server. Departments without a rule show as "Check rules". Your organisation can override a rule for itself.</p>
      {err && <p className="text-xs text-rose-400">{err}</p>}
      <table className="data-table text-xs">
        <thead><tr><th>Department</th><th>Work</th><th>Similar works (count × % of value)</th><th>Turnover</th><th>Learned from</th><th /></tr></thead>
        <tbody>
          {overrides.map((r) => row(r, true))}
          {(q.data.rules || []).map((r) => row(r, false))}
          {!overrides.length && !(q.data.rules || []).length && <tr><td colSpan={6} className="text-[var(--text-muted)]">No approved rules yet.</td></tr>}
        </tbody>
      </table>
      {q.data.can_edit && (form ? (
        <div className="flex flex-wrap items-end gap-2 rounded-md border border-[var(--border)] p-3">
          {[['dept_name', 'Department', 'e.g. MMRDA', 'w-56'], ['dept_pattern', 'Also matches', 'comma separated', 'w-48'], ['tiers', 'Similar works', '1x80, 2x50, 3x40', 'w-36'], ['pct', 'Turnover %', '30', 'w-20'], ['years', 'Years', '5', 'w-16']].map(([k, label, ph, w]) => (
            <label key={k} className="block"><span className="mb-1 block text-[11px] text-[var(--text-muted)]">{label}</span>
              <input className={cn('input-field h-8 text-xs', w)} placeholder={ph} value={form[k]} onChange={(e) => setForm((o) => ({ ...o, [k]: e.target.value }))} /></label>
          ))}
          <label className="block"><span className="mb-1 block text-[11px] text-[var(--text-muted)]">Work type</span>
            <select className="input-field h-8 text-xs" value={form.work_type} onChange={(e) => setForm((o) => ({ ...o, work_type: e.target.value }))}>{workTypes.map((w) => <option key={w} value={w}>{WORK_TYPE_LABELS[w] || w}</option>)}</select></label>
          <label className="block"><span className="mb-1 block text-[11px] text-[var(--text-muted)]">Basis</span>
            <select className="input-field h-8 text-xs" value={form.basis} onChange={(e) => setForm((o) => ({ ...o, basis: e.target.value }))}><option value="avg">Average</option><option value="total">Total</option></select></label>
          <button className="btn-primary h-8 text-xs" onClick={save}>Save override</button>
          <button className="btn-secondary h-8 text-xs" onClick={() => setForm(null)}>Cancel</button>
        </div>
      ) : (
        <button className="btn-secondary h-8 gap-1 text-xs" onClick={() => setForm({ dept_name: '', dept_pattern: '', work_type: 'building', tiers: '', basis: 'avg', pct: '', years: 5 })}><Plus size={12} />Add our own rule</button>
      ))}
    </div>
  );
}
