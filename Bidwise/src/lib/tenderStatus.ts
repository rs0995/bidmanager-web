import { useSyncExternalStore } from 'react';
import { api, ServerTender } from './api';
import { readJSON, writeJSON } from './kv';
import { queryClient } from './queryClient';
import { addAlert } from './alerts';
import { tenderKey } from './store';

// "Check status" for a closed or archived tender: the server reads the portal's Tender
// Stage, saves it as the tender's status and, for result stages, downloads the result
// files. Ported from BM Pro's lib/tenderStatus.js. The running check is kept on the
// device (by portal tender ID) so its poll resumes after a restart.

const PENDING_KEY = 'bw.pendingTenderStatus';
export const TENDER_STATUS_KEYS = [PENDING_KEY];

const QUICK_POLL_MS = 5_000;
const QUICK_POLLS = 8;
const POLL_MS = 15_000;
const MAX_POLLS = 60;
const MAX_ERRORS = 3;
/** Each check costs a CAPTCHA and a browser session on the server. */
export const STATUS_COOLDOWN_MS = 6 * 60 * 60 * 1000;

type Pending = {
  jobId: string;
  tenderDbId: number;
  title: string;
  beforeStatus: string;
  beforeChecked: number;
};

export type StatusResult =
  | {
      ok: true;
      status: string;
      statusChanged: boolean;
      resultFiles: number;
      lastCheckedAt: number;
    }
  | { ok: false; error: string };

let pending: Record<string, Pending> = readJSON(PENDING_KEY, {});
const listeners = new Set<() => void>();
const emit = () => listeners.forEach(fn => fn());

export function rehydrateTenderStatus() {
  pending = readJSON(PENDING_KEY, {});
  emit();
}

function setPending(key: string, entry: Pending | null) {
  const next = { ...pending };
  if (entry) next[key] = entry;
  else delete next[key];
  pending = next;
  writeJSON(PENDING_KEY, pending);
  emit();
}

const keyOf = (t: Pick<ServerTender, 'id' | 'tender_id'>) =>
  tenderKey(t.tender_id || '') || String(t.id);

export const isStatusPending = (key: string) =>
  Boolean(key) && tenderKey(key) in pending;

/** Server time of the last status check (ms), or null. */
export const statusCheckedAt = (
  t: Pick<ServerTender, 'last_status_checked_at'>,
) => (Number(t.last_status_checked_at) || 0) * 1000 || null;

/** Whether a check may run now; `t` must be a fresh read so the server's time counts. */
export function statusGate(t: Pick<ServerTender, 'last_status_checked_at'>) {
  const last = statusCheckedAt(t);
  return {
    allowed: !last || Date.now() - last >= STATUS_COOLDOWN_MS,
    lastCheckedAt: last,
    nextAt: last ? last + STATUS_COOLDOWN_MS : null,
  };
}

const done = new Map<string, (r: StatusResult) => void>();

export async function requestStatusCheck(
  t: Pick<
    ServerTender,
    'id' | 'tender_id' | 'title' | 'status' | 'last_status_checked_at'
  >,
  onDone?: (r: StatusResult) => void,
) {
  const key = keyOf(t);
  const { job_id } = await api.fetchTenderStatus(t.id);
  const entry: Pending = {
    jobId: job_id,
    tenderDbId: Number(t.id),
    title: t.title || t.tender_id,
    beforeStatus: String(t.status || ''),
    beforeChecked: Number(t.last_status_checked_at) || 0,
  };
  setPending(key, entry);
  if (onDone) done.set(key, onDone);
  poll(key, 0, 0);
  return job_id;
}

function report(key: string, r: StatusResult) {
  done.get(key)?.(r);
  done.delete(key);
}

async function finish(key: string, entry: Pending, jobError: string | null) {
  const id = entry.tenderDbId;
  let fresh: ServerTender | null = null;
  let resultFiles = 0;
  try {
    fresh = await queryClient.fetchQuery({
      queryKey: ['tender', String(id)],
      queryFn: () => api.tender(id),
      staleTime: 0,
    });
    const page = await api
      .tenderDocuments(id, { file_type: 'result' })
      .catch(() => null);
    resultFiles = page?.items?.length ?? 0;
  } catch {
    // Report what is known.
  }
  setPending(key, null);
  queryClient.invalidateQueries({ queryKey: ['tenders'] });
  queryClient.invalidateQueries({ queryKey: ['tender', String(id)] });
  queryClient.invalidateQueries({ queryKey: ['tender-docs', String(id)] });
  const checked = Number(fresh?.last_status_checked_at) || 0;
  // A job can be reported failed although the stage was read and saved.
  if (jobError && !(checked > entry.beforeChecked)) {
    report(key, { ok: false, error: jobError });
    return;
  }
  const status = String(fresh?.status || '');
  const statusChanged = Boolean(status) && status !== entry.beforeStatus;
  if (statusChanged)
    addAlert({
      kind: 'change',
      message: `Status of “${entry.title}”: ${status}.`,
      tenderId: String(id),
    });
  report(key, {
    ok: true,
    status,
    statusChanged,
    resultFiles,
    lastCheckedAt: checked ? checked * 1000 : Date.now(),
  });
}

async function poll(key: string, attempt: number, errors: number) {
  const entry = pending[key];
  if (!entry) return;
  try {
    const { status, error } = await api.downloadStatus(
      entry.tenderDbId,
      entry.jobId,
    );
    if (status === 'completed') return finish(key, entry, null);
    if (status === 'failed')
      return finish(key, entry, error || 'The status check failed.');
    if (attempt >= MAX_POLLS)
      return finish(key, entry, 'Timed out waiting for the server.');
    setTimeout(
      () => poll(key, attempt + 1, 0),
      attempt < QUICK_POLLS ? QUICK_POLL_MS : POLL_MS,
    );
  } catch (e) {
    if (errors + 1 >= MAX_ERRORS) {
      setPending(key, null);
      report(key, {
        ok: false,
        error: (e as Error)?.message || 'Network error.',
      });
      return;
    }
    setTimeout(() => poll(key, attempt + 1, errors + 1), POLL_MS);
  }
}

/** Picks up checks that were running when the app closed. */
export function resumeStatusChecks() {
  Object.keys(pending).forEach(key => poll(key, 0, 0));
}

const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};

/** Whether a status check is running for this portal tender ID. */
export function useStatusPending(refId: string) {
  return useSyncExternalStore(
    subscribe,
    () => isStatusPending(refId),
    () => isStatusPending(refId),
  );
}
