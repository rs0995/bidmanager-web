import React, { useState, useEffect, useRef, useMemo, useCallback } from 'react';
import {
  Server, Sliders, Layers, Folder, Terminal, Database, Activity, Clock, HardDrive,
  Globe, Key, Search, X, Check, AlertTriangle, RefreshCw, Play, Pause, Trash2,
  Download, Upload, Plus, RotateCcw, Loader2, ChevronRight, ChevronDown, ArrowLeft,
  Copy, ExternalLink, Filter, ShieldCheck, Zap, FileText,
  Eye, Bell, SkipForward, Timer, Send, Users, Ban, Archive, Pencil, Sparkles, MessageSquare
} from 'lucide-react';
import bmServerIcon from './src/assets/bm-server-icon.svg';

/* ────────────────────────────────────────────────────────────────────────────
   BidManager Control — operator console for the Cloud Run backend.

   Wired to a real backend via `createApi(base, adminKey)` below — every method
   still matches the endpoint noted in its original // WIRE: comment.
   ──────────────────────────────────────────────────────────────────────────── */

const c = {
  paper: '#E9EDF1', card: '#FFFFFF', rule: '#C6D0DA', ruleSoft: '#DFE6EC',
  ink: '#15202A', ink60: '#5A6874', ink40: '#8794A0',
  indigo: '#23408E', indigoSoft: '#E4E9F6',
  stamp: '#B23227', stampSoft: '#F7E4E1',
  seal: '#1C7355', sealSoft: '#E0F0EA',
  amber: '#8A5A0E', amberSoft: '#F6EAD5',
  console: '#111A22', consoleRule: '#233240', consoleInk: '#C4D2DE',
};

const mono = "'IBM Plex Mono', ui-monospace, SFMono-Regular, monospace";
const sans = "'IBM Plex Sans', ui-sans-serif, system-ui, sans-serif";
const cond = "'IBM Plex Sans Condensed', 'IBM Plex Sans', sans-serif";

/* ═══════════════════════════ MOCK API ═══════════════════════════════════════
   Replace each method body with a real fetch. Signatures should stay stable
   so no component needs to change during wiring.
   ═════════════════════════════════════════════════════════════════════════ */

// OCI Ampere VM (migrated off Google Cloud Run 2026-08-28). Matches BIDMANAGER_DOMAIN
// in deploy/oci/.env. IP-pinned sslip.io hostname until a real domain is put in front.
const PRODUCTION_API_BASE = 'https://161.118.170.233.sslip.io';
const LEGACY_PRODUCTION_API_BASE = 'https://bidmanager-api-3xk2.a.run.app';
const LEGACY_PRODUCTION_API_BASES = [
  LEGACY_PRODUCTION_API_BASE,
  'https://bidmanager-server-426342323597.asia-south1.run.app',
  'https://bidmanager-backend-zz2boi3jzq-el.a.run.app',
  // Retired Google Cloud Run production URLs — kept here so saved operator profiles
  // auto-repoint to PRODUCTION_API_BASE (see the migration at ~line 2433).
  'https://bidmanager-backend-426342323597.asia-south1.run.app',
];
const PRODUCTION_STORAGE_ROOT = 'gdrive://1h3dDknN6sVsv-T-6e3kFqnEc2Sooa9sS';
const DESKTOP_LOCAL_API_BASE = typeof window !== 'undefined'
  ? String(window.bidmanagerDesktop?.localApiBase || '').replace(/\/+$/, '')
  : '';
const LOCAL_API_BASE = DESKTOP_LOCAL_API_BASE || 'http://127.0.0.1:8090';

const ENVS = {
  prod:    { label: 'Production', base: PRODUCTION_API_BASE, region: 'asia-south1', desc: 'The live Cloud Run service — real client apps hit this.' },
  staging: { label: 'Staging',    base: 'https://bidmanager-api-stg.a.run.app',  region: 'asia-south1', desc: 'A separate Cloud Run service for testing changes before they reach production.' },
  local:   { label: 'Local',      base: 'http://127.0.0.1:8090',                 region: 'localhost',   desc: 'A FastAPI server running on this machine — for development.' },
};
ENVS.local.base = LOCAL_API_BASE;

const DEFAULT_CONFIG = {
  schedule_enabled: true,
  scrape_interval_minutes: 180,
  portal_mahatenders: true,
  portal_etenders: true,
  portal_eprocure: false,
  max_concurrent_sessions: 2,
  page_load_timeout_s: 45,
  download_session_idle_min: 15,
  retry_attempts: 3,
  retry_backoff_s: 20,
  headless: true,
  rotate_user_agent: true,
  proxy_pool: 'residential',
  captcha_ai_provider: 'manual',
  captcha_ai_model: '',
  captcha_ai_api_key: '',
  captcha_ai_api_key_set: false,
  captcha_ai_endpoint: '',
  captcha_manual_fallback: true,
  captcha_handover_after_attempts: 2,
  captcha_manual_wait_s: 180,
  captcha_alert_channel: 'desktop',
  max_file_size_mb: 80,
  allowed_extensions: 'pdf, zip, rar, xls, xlsx, doc, docx',
  gcs_bucket: '',
  storage_prefix: 'tenders/',
  signed_url_ttl_min: 15,
  dedupe_by_tender_id: true,
  job_ttl_minutes: 45,
  job_queue_ttl_minutes: 720,
  job_stall_minutes: 5,
  job_stall_retry_minutes: 10,
  max_queue_depth: 25,
  poll_interval_ms: 1200,
  read_only_mode: false,
  require_admin_key: true,
  archive_daily_enabled: true,
  archive_daily_hour: 20,
  scheduler_downtime_from: '',
  scheduler_downtime_to: '',
  scheduler_downtime_days: '',
};

const WEEKDAY_OPTIONS = [
  { key: 'sun', label: 'Sun' }, { key: 'mon', label: 'Mon' }, { key: 'tue', label: 'Tue' },
  { key: 'wed', label: 'Wed' }, { key: 'thu', label: 'Thu' }, { key: 'fri', label: 'Fri' },
  { key: 'sat', label: 'Sat' },
];
// New repeating saved jobs run every day except Sunday unless changed.
const DEFAULT_RUN_DAYS = 'mon,tue,wed,thu,fri,sat';

const LOG_SOURCES = ['api', 'scraper', 'worker', 'storage', 'db'];
const LOG_FILTERS_KEY = 'bidmanager.admin.log-filters.v1';
const LOG_LEVELS = ['debug', 'info', 'warn', 'error'];

function loadLogFilters() {
  const defaults = { levels: ['info', 'warn', 'error'], source: 'all', q: '' };
  try {
    const saved = JSON.parse(localStorage.getItem(LOG_FILTERS_KEY) || 'null');
    if (!saved || !Array.isArray(saved.levels)) return defaults;
    return {
      levels: saved.levels.filter((level) => LOG_LEVELS.includes(level)),
      source: saved.source === 'all' || LOG_SOURCES.includes(saved.source) ? saved.source : 'all',
      q: typeof saved.q === 'string' ? saved.q : '',
    };
  } catch {
    return defaults;
  }
}
/* ─────────────────────────── REAL API ────────────────────────────────────
   Fetch wrapper + per-connection API client. Every method below keeps the
   same name/argument shape the panels already call — only the body changed
   from a mock delay to a real request against the admin backend.
   ───────────────────────────────────────────────────────────────────────── */

async function apiFetch(base, path, { method = 'GET', adminKey, body } = {}) {
  const url = `${String(base || '').replace(/\/+$/, '')}${path}`;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 30000);
  let res;
  try {
    res = await fetch(url, {
      method,
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        ...(adminKey ? { 'x-admin-key': adminKey } : {}),
      },
      body: body != null ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    if (err?.name === 'AbortError') throw new Error(`Request timed out: ${path}`);
    throw new Error(`Could not reach backend: ${err?.message || err}`);
  } finally {
    clearTimeout(timeout);
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { message: text }; }
  if (!res.ok) {
    const message = (data && (data.detail || data.message)) || `${res.status} ${res.statusText}`;
    throw new Error(message);
  }
  return data;
}

function createApi(base, adminKey) {
  return {
    // WIRE: GET /admin/captchas/pending (polling — the backend tracks a single
    // pending captcha at a time, so this always returns 0 or 1 items)
    async captchaQueue() {
      const raw = await apiFetch(base, '/admin/captchas/pending', { adminKey });
      return (raw.captchas || []).filter(Boolean).map((cap) => ({
        id: cap.id,
        jobId: cap.jobId || '—',
        tenderId: cap.tenderId || '—',
        portal: cap.portal || '—',
        image: cap.image,
        // The backend doesn't track per-captcha AI attempt history on this
        // endpoint — shown as zero/placeholder rather than invented.
        aiAttempts: 0,
        aiGuess: '—',
        aiConfidence: 0,
        reason: cap.reason || 'Manual captcha required',
        receivedAt: cap.receivedAt,
        expiresAt: cap.expiresAt,
      }));
    },
    // WIRE: POST /admin/captchas/{id}/answer  { answer }
    async answerCaptcha(id, answer) {
      return apiFetch(base, `/admin/captchas/${encodeURIComponent(id)}/answer`, {
        method: 'POST', adminKey, body: { answer },
      });
    },
    // WIRE: POST /admin/captchas/{id}/refresh — known limitation: there's no
    // hook into the paused scraper session to trigger a real portal reload,
    // so the backend re-serves the same cached image.
    async refreshCaptcha(id) {
      return apiFetch(base, `/admin/captchas/${encodeURIComponent(id)}/refresh`, {
        method: 'POST', adminKey,
      });
    },
    // WIRE: POST /admin/captchas/{id}/skip  { action: 'requeue' | 'abandon' }
    async skipCaptcha(id, action) {
      return apiFetch(base, `/admin/captchas/${encodeURIComponent(id)}/skip`, {
        method: 'POST', adminKey, body: { action },
      });
    },
    // WIRE: GET /admin/captchas/stats
    async captchaStats() {
      const raw = await apiFetch(base, '/admin/captchas/stats', { adminKey });
      // The backend doesn't keep a rolling solve-rate ledger — surfaced as
      // zero rather than fabricated history.
      return {
        autoSolved: 0,
        handedOver: raw.pending ?? 0,
        solvedByYou: 0,
        timedOut: 0,
        avgResponseS: 0,
        autoRate: 0,
      };
    },

    // WIRE: GET /admin/health
    async health() {
      const raw = await apiFetch(base, '/admin/health', { adminKey });
      return {
        status: raw.status || 'unknown',
        revision: raw.revision || '—',
        image: raw.service || '—',
        region: raw.region || '—',
        instances: raw.instances ?? 1,
        minInstances: raw.minInstances ?? 1,
        maxInstances: raw.maxInstances ?? 1,
        // Cloud Run's per-instance CPU/memory allocation isn't exposed
        // through env vars — would need the Cloud Run Admin API + extra IAM.
        cpu: '—',
        memory: '—',
        uptimeSeconds: raw.uptimeSeconds ?? 0,
        lastDeploy: raw.lastDeploy || new Date().toISOString(),
        checks: raw.checks || [],
        providers: raw.providers || null,
        cloudPushConfigured: !!raw.cloudPushConfigured,
      };
    },
    // WIRE: POST /admin/push-to-cloud — pushes all locally-scraped tenders + files
    // (not yet pushed) into the shared Postgres DB and Drive folder.
    async pushToCloud() {
      return apiFetch(base, '/admin/push-to-cloud', { method: 'POST', adminKey });
    },
    // WIRE: GET /admin/metrics
    async metrics() {
      const raw = await apiFetch(base, '/admin/metrics', { adminKey });
      return {
        requests1h: raw.requests1h ?? 0,
        errorRate: raw.errorRate ?? 0,
        p95: raw.p95 ?? 0,
        p99: raw.p99 ?? 0,
        cpuPct: raw.cpuPct ?? 0,
        memPct: raw.memPct ?? 0,
      };
    },
    // WIRE: GET /admin/config   ·   PUT /admin/config
    async getConfig() {
      const raw = await apiFetch(base, '/admin/config', { adminKey });
      return raw.settings;
    },
    async putConfig(next) {
      const raw = await apiFetch(base, '/admin/config', {
        method: 'PUT', adminKey, body: { settings: next },
      });
      return raw.settings;
    },

    // WIRE: GET /admin/jobs
    async jobs() {
      const raw = await apiFetch(base, '/admin/jobs', { adminKey });
      return (raw.jobs || []).map((j) => ({
        id: j.id,
        tenderId: j.tenderId || '',
        portal: j.portal || '',
        kind: j.kind || '',
        status: j.status === 'completed' ? 'done' : j.status,
        progress: j.progress ?? 0,
        startedAt: j.startedAt || null,
        createdAt: j.createdAt || null,
        error: j.error || '',
      }));
    },
    // WIRE: GET /admin/jobs/archive — finished jobs cleared in the last 30 days
    async jobsArchive() {
      const raw = await apiFetch(base, '/admin/jobs/archive', { adminKey });
      return (raw.jobs || []).map((j) => ({
        id: j.id,
        tenderId: j.tenderId || '',
        portal: j.portal || '',
        kind: j.kind || '',
        status: j.status === 'completed' ? 'done' : j.status,
        progress: j.status === 'done' || j.status === 'completed' ? 100 : 0,
        startedAt: j.startedAt || null,
        createdAt: j.createdAt || null,
        finishedAt: j.finishedAt || null,
        archivedAt: j.archivedAt || null,
        archived: true,
        error: j.error || '',
      }));
    },
    // WIRE: POST /admin/jobs/{id}/cancel · POST /admin/jobs/{id}/retry · POST /admin/jobs/purge
    async jobAction(id, kind) {
      if (!id) return apiFetch(base, '/admin/jobs/purge', { method: 'POST', adminKey });
      return apiFetch(base, `/admin/jobs/${encodeURIComponent(id)}/${kind}`, { method: 'POST', adminKey });
    },
    async websites() {
      return apiFetch(base, '/v1/websites', { adminKey });
    },
    async createWebsite(name, url, statusUrl, portalType) {
      const body = { name, url, status_url: statusUrl || '' };
      if (portalType) body.portal_type = portalType;
      return apiFetch(base, '/v1/websites', { method: 'POST', adminKey, body });
    },
    async updateWebsite(id, name, url, statusUrl) {
      return apiFetch(base, `/v1/websites/${Number(id)}`, {
        method: 'PUT', adminKey, body: { name, url, status_url: statusUrl || '' },
      });
    },
    async deleteWebsite(id) {
      return apiFetch(base, `/v1/websites/${Number(id)}`, { method: 'DELETE', adminKey });
    },
    async startScrape(websiteId, refreshOrganizations = true) {
      return apiFetch(base, '/admin/jobs/scrape', {
        method: 'POST', adminKey,
        body: { website_id: Number(websiteId), refresh_organizations: refreshOrganizations },
      });
    },
    async organizations(websiteId, search = '') {
      const qs = search ? `?search=${encodeURIComponent(search)}` : '';
      return apiFetch(base, `/v1/websites/${Number(websiteId)}/organizations${qs}`, { adminKey });
    },
    async tenders(websiteId, search = '') {
      const params = new URLSearchParams({ archived: 'false', limit: '1000', sort: 'closing_date', order: 'asc' });
      if (search) params.set('search', search);
      return apiFetch(base, `/v1/websites/${Number(websiteId)}/tenders?${params.toString()}`, { adminKey });
    },
    async archivedTenders(websiteId, search = '') {
      const params = new URLSearchParams({ archived: 'true', limit: '1000', sort: 'closing_date', order: 'desc' });
      if (search) params.set('search', search);
      return apiFetch(base, `/v1/websites/${Number(websiteId)}/tenders?${params.toString()}`, { adminKey });
    },
    async fetchTenderStatus(tenderDbId) {
      return apiFetch(base, `/v1/tenders/${Number(tenderDbId)}/fetch-status`, { method: 'POST', adminKey });
    },
    async scrapeOrganizations(websiteId, orgIds, all = false) {
      if (all) {
        return apiFetch(base, `/v1/websites/${Number(websiteId)}/tenders/fetch-all`, {
          method: 'POST', adminKey,
        });
      }
      return apiFetch(base, `/v1/websites/${Number(websiteId)}/tenders/fetch-selected`, {
        method: 'POST', adminKey, body: { org_ids: orgIds, download_after: false },
      });
    },
    async refreshTenders(websiteId, tenderIds) {
      return apiFetch(base, `/v1/websites/${Number(websiteId)}/tenders/refresh-batch`, {
        method: 'POST', adminKey,
        body: { tender_ids: tenderIds },
      });
    },
    async downloadTenders(websiteId, tenderIds, all = false, mode = 'auto') {
      return apiFetch(base, `/v1/websites/${Number(websiteId)}/tenders/download-batch`, {
        method: 'POST', adminKey,
        body: { tender_ids: tenderIds, all_tenders: all, mode },
      });
    },
    async savedCustomJobs(owner) {
      const raw = await apiFetch(base, `/admin/custom-jobs?owner=${encodeURIComponent(owner)}`, { adminKey });
      return raw.jobs || [];
    },
    async savedCustomJobScope(id) {
      return apiFetch(base, `/admin/custom-jobs/${Number(id)}/scope`, { adminKey });
    },
    async saveCustomJob(definition, id = null) {
      return apiFetch(base, id ? `/admin/custom-jobs/${Number(id)}` : '/admin/custom-jobs', {
        method: id ? 'PUT' : 'POST', adminKey, body: definition,
      });
    },
    async runSavedCustomJob(id, owner) {
      return apiFetch(base, `/admin/custom-jobs/${Number(id)}/run?owner=${encodeURIComponent(owner)}`, {
        method: 'POST', adminKey,
      });
    },
    async deleteSavedCustomJob(id, owner) {
      return apiFetch(base, `/admin/custom-jobs/${Number(id)}?owner=${encodeURIComponent(owner)}`, {
        method: 'DELETE', adminKey,
      });
    },
    // WIRE: POST /admin/custom-jobs/{id}/schedule — pause/resume a job without editing it
    async savedJobSetSchedule(id, enabled) {
      return apiFetch(base, `/admin/custom-jobs/${Number(id)}/schedule`, {
        method: 'POST', adminKey, body: { enabled: Boolean(enabled) },
      });
    },
    // WIRE: GET /admin/bookmark-scrape/suppressed — websites where an admin deleted
    // the auto-managed "Bookmarks · <site>" job (won't be recreated until resumed).
    async bookmarkScrapeSuppressed() {
      const raw = await apiFetch(base, '/admin/bookmark-scrape/suppressed', { adminKey });
      return raw.items || [];
    },
    async bookmarkScrapeResume(websiteId) {
      return apiFetch(base, '/admin/bookmark-scrape/resume', {
        method: 'POST', adminKey, body: { website_id: Number(websiteId) },
      });
    },

    // WIRE: GET /admin/users — every account that has ever signed in from the client app
    async clientUsers() {
      const raw = await apiFetch(base, '/admin/users', { adminKey });
      return raw.items || [];
    },
    // WIRE: GET /admin/users/{id} — includes recent client_activity_log rows
    async clientUserDetail(id) {
      return apiFetch(base, `/admin/users/${Number(id)}`, { adminKey });
    },
    // WIRE: POST /admin/users/{id}/suspend — revokes all of that user's tokens immediately
    async suspendClientUser(id) {
      return apiFetch(base, `/admin/users/${Number(id)}/suspend`, { method: 'POST', adminKey });
    },
    // WIRE: POST /admin/users/{id}/reactivate
    async reactivateClientUser(id) {
      return apiFetch(base, `/admin/users/${Number(id)}/reactivate`, { method: 'POST', adminKey });
    },
    // WIRE: POST /admin/users/{id}/reset-sync — wipes the server copy of this
    // user's cloud sync blob (bookmarks/projects/templates/checklist).
    async clientUserResetSync(id) {
      return apiFetch(base, `/admin/users/${Number(id)}/reset-sync`, { method: 'POST', adminKey });
    },
    // WIRE: PUT /admin/users/{id}/permissions — partial {active, archived, bookmarks, projects}
    async setUserPermissions(id, changes) {
      return apiFetch(base, `/admin/users/${Number(id)}/permissions`, { method: 'PUT', adminKey, body: changes });
    },
    // Organisations (server/org_access.py)
    async orgs() {
      const raw = await apiFetch(base, '/admin/orgs', { adminKey });
      return raw.items || [];
    },
    async org(id) {
      return apiFetch(base, `/admin/orgs/${Number(id)}`, { adminKey });
    },
    async createOrg(name, adminUserId) {
      return apiFetch(base, '/admin/orgs', { method: 'POST', adminKey, body: { name, admin_user_id: Number(adminUserId) } });
    },
    async renameOrg(id, name) {
      return apiFetch(base, `/admin/orgs/${Number(id)}`, { method: 'PUT', adminKey, body: { name } });
    },
    async dissolveOrg(id, retain) {
      return apiFetch(base, `/admin/orgs/${Number(id)}?retain=${retain ? 'true' : 'false'}`, { method: 'DELETE', adminKey });
    },
    async regenerateJoinCode(id) {
      return apiFetch(base, `/admin/orgs/${Number(id)}/join-code/regenerate`, { method: 'POST', adminKey });
    },
    async addOrgMember(id, userId, role) {
      return apiFetch(base, `/admin/orgs/${Number(id)}/members`, { method: 'POST', adminKey, body: { user_id: Number(userId), role } });
    },
    async approveJoinRequest(id, requestId) {
      return apiFetch(base, `/admin/orgs/${Number(id)}/join-requests/${Number(requestId)}/approve`, { method: 'POST', adminKey, body: {} });
    },
    async rejectJoinRequest(id, requestId) {
      return apiFetch(base, `/admin/orgs/${Number(id)}/join-requests/${Number(requestId)}/reject`, { method: 'POST', adminKey });
    },
    async setMemberRole(id, userId, role) {
      return apiFetch(base, `/admin/orgs/${Number(id)}/members/${Number(userId)}/role`, { method: 'PUT', adminKey, body: { role } });
    },
    async delinkMember(id, userId, retain) {
      return apiFetch(base, `/admin/orgs/${Number(id)}/members/${Number(userId)}/delink`, { method: 'POST', adminKey, body: { retain: Boolean(retain) } });
    },

    // WIRE: GET /admin/storage?prefix=
    async storage(prefix) {
      const qs = prefix ? `?prefix=${encodeURIComponent(prefix)}` : '';
      const raw = await apiFetch(base, `/admin/storage${qs}`, { adminKey });
      return {
        folders: (raw.folders || []).map((f) => ({ name: f.name, items: f.items, size: f.sizeBytes })),
        files: (raw.files || []).map((f) => ({ name: f.name, size: f.sizeBytes, modified: f.modified })),
      };
    },
    // WIRE: GET /admin/storage/usage
    async storageUsage() {
      const raw = await apiFetch(base, '/admin/storage/usage', { adminKey });
      return {
        used: raw.usedBytes ?? 0,
        quota: raw.quotaBytes ?? null,
        objects: raw.objects ?? 0,
        lifecycleDays: null,
        provider: raw.provider || '',
        label: raw.label || '',
        root: raw.root || '',
      };
    },
    // WIRE: DELETE /admin/storage · POST /admin/storage/folder · POST /admin/storage/signed-url
    async storageAction(action, payload = {}) {
      if (action === 'folder') {
        return apiFetch(base, '/admin/storage/folder', { method: 'POST', adminKey, body: payload });
      }
      if (action === 'delete') {
        return apiFetch(base, '/admin/storage', { method: 'DELETE', adminKey, body: payload });
      }
      if (action === 'signed-url') {
        return apiFetch(base, '/admin/storage/signed-url', { method: 'POST', adminKey, body: payload });
      }
      throw new Error(`Unknown storage action: ${action}`);
    },

    // WIRE: GET /admin/db/stats
    async dbStats() {
      const raw = await apiFetch(base, '/admin/db/stats', { adminKey });
      return {
        engine: raw.engine === 'postgres' ? 'PostgreSQL' : 'SQLite',
        host: raw.host || '—',
        sizeBytes: raw.sizeBytes ?? 0,
        // This codebase opens a connection per request rather than keeping a
        // pool, so there's no real pool to report — shown as zero, not faked.
        pool: { active: 0, idle: 0, max: 0 },
        migration: '—',
        tables: (raw.tables || []).map((t) => ({ name: t.name, rows: t.rows, size: t.sizeBytes })),
        backups: (raw.backups || []).map((b) => ({ id: b.id, at: b.at, size: b.sizeBytes, kind: b.kind })),
      };
    },
    // WIRE: POST /admin/db/backup · POST /admin/db/vacuum
    async dbAction(kind) {
      if (kind === 'backup') return apiFetch(base, '/admin/db/backup', { method: 'POST', adminKey });
      if (kind === 'vacuum') return apiFetch(base, '/admin/db/vacuum', { method: 'POST', adminKey });
      throw new Error(`Unknown db action: ${kind}`);
    },

    // WIRE: POST /admin/server/{restart|drain|pause-scheduler}
    async serverAction(kind) {
      return apiFetch(base, `/admin/server/${kind}`, { method: 'POST', adminKey });
    },
  };
}

/* ═══════════════════════════ PRIMITIVES ═════════════════════════════════ */

const fmtBytes = (n) => {
  if (n == null) return '—';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return `${v >= 100 ? v.toFixed(0) : v.toFixed(1)} ${u[i]}`;
};
const fmtDur = (ms) => {
  if (ms == null) return '—';
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  const h = Math.floor(s / 3600);
  if (h < 24) return `${h}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
};
const fmtTime = (d) =>
  d.toLocaleTimeString('en-GB', { hour12: false }) + '.' + String(d.getMilliseconds()).padStart(3, '0');
const toDateTimeLocal = (epochSeconds = (Date.now() / 1000) + 3600) => {
  const date = new Date(Number(epochSeconds) * 1000);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 16);
};
// Server UI-wide date display: always D/M/YYYY (day-first), never the
// browser's locale-default M/D/YYYY. `value` is a Date, epoch ms, or an
// ISO/date string; pass { seconds: false } to drop the seconds component.
const fmtDateTime = (value, { seconds = true } = {}) => {
  if (value == null || value === '') return '—';
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  const time = date.toLocaleTimeString('en-US', {
    hour: 'numeric', minute: '2-digit', ...(seconds ? { second: '2-digit' } : {}), hour12: true,
  });
  return `${date.getDate()}/${date.getMonth() + 1}/${date.getFullYear()}, ${time}`;
};

function Mono({ children, style, className = '' }) {
  return <span className={className} style={{ fontFamily: mono, ...style }}>{children}</span>;
}

/* The signature device: a ruled register line with a dot leader.
   Used only for read-only vitals — never for editable fields. */
function RegisterRow({ label, value, tone }) {
  return (
    <div className="flex items-baseline gap-2 py-1">
      <span style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', whiteSpace: 'nowrap' }}>
        {label}
      </span>
      <span className="flex-1 self-end mb-1" style={{ borderBottom: `1px dotted ${c.rule}` }} />
      <span style={{ fontFamily: mono, fontSize: 12.5, color: tone || c.ink, whiteSpace: 'nowrap' }}>{value}</span>
    </div>
  );
}

function Panel({ code, title, note, right, children }) {
  return (
    <section className="mb-6">
      <header className="flex items-end justify-between gap-4 pb-2 mb-3" style={{ borderBottom: `1px solid ${c.rule}` }}>
        <div className="flex items-baseline gap-3 min-w-0">
          <span style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '0.16em', color: c.indigo, border: `1px solid ${c.rule}`, padding: '2px 6px', background: c.card }}>
            {code}
          </span>
          <h2 style={{ fontFamily: cond, fontWeight: 700, fontSize: 21, letterSpacing: '-0.005em', color: c.ink }}>{title}</h2>
          {note && <span className="hidden sm:inline truncate" style={{ fontSize: 12.5, color: c.ink60 }}>{note}</span>}
        </div>
        {right}
      </header>
      {children}
    </section>
  );
}

function Card({ children, pad = true, style }) {
  return (
    <div style={{ background: c.card, border: `1px solid ${c.rule}`, ...style }} className={pad ? 'p-3.5' : ''}>
      {children}
    </div>
  );
}

/* Compact ledger totals row — replaces a grid of separate stat cards with one
   ruled strip divided by hairlines, matching the register-row idiom used
   elsewhere instead of boxy dashboard tiles. */
function StatStrip({ items, note }) {
  return (
    <Card pad={false} style={{ marginBottom: 10 }}>
      <div className="flex flex-wrap items-stretch">
        {items.map(([label, value, color], i) => (
          <div key={label} className="flex-1 px-4 py-2" style={{ minWidth: 110, borderLeft: i > 0 ? `1px solid ${c.ruleSoft}` : 'none' }}>
            <div style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.12em', textTransform: 'uppercase', color: c.ink60 }}>{label}</div>
            <div style={{ fontFamily: mono, fontSize: 23, color, lineHeight: 1.25, marginTop: 2 }}>{value}</div>
          </div>
        ))}
        {note && (
          <div className="flex items-center px-4 py-2 ml-auto" style={{ borderLeft: `1px solid ${c.ruleSoft}` }}>
            <span style={{ fontSize: 11, color: c.ink40, whiteSpace: 'nowrap' }}>{note}</span>
          </div>
        )}
      </div>
    </Card>
  );
}

function SubHead({ children }) {
  return (
    <div style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '0.14em', textTransform: 'uppercase', color: c.ink60 }} className="mb-3">
      {children}
    </div>
  );
}

function Btn({ children, onClick, variant = 'default', icon: Icon, disabled, busy, size = 'md', style }) {
  const v = {
    default: { bg: c.card, fg: c.ink, bd: c.rule },
    primary: { bg: c.indigo, fg: '#fff', bd: c.indigo },
    success: { bg: c.seal, fg: '#fff', bd: c.seal },
    danger:  { bg: c.card, fg: c.stamp, bd: '#E3B7B1' },
    ghost:   { bg: 'transparent', fg: c.ink60, bd: 'transparent' },
  }[variant];
  const p = size === 'sm' ? '4px 8px' : '7px 12px';
  return (
    <button
      onClick={onClick}
      disabled={disabled || busy}
      className="inline-flex items-center justify-center gap-1.5 transition-opacity disabled:opacity-45"
      style={{
        background: v.bg, color: v.fg, border: `1px solid ${v.bd}`, padding: p,
        fontFamily: sans, fontSize: size === 'sm' ? 11.5 : 12.5, fontWeight: 500, cursor: disabled ? 'not-allowed' : 'pointer',
        ...style,
      }}
    >
      {busy ? <Loader2 size={13} className="animate-spin" /> : Icon ? <Icon size={13} /> : null}
      {children}
    </button>
  );
}

function Pill({ state, children }) {
  const t = {
    ok:      { bg: c.sealSoft,  fg: c.seal,   bd: '#B7DCCC' },
    warn:    { bg: c.amberSoft, fg: c.amber,  bd: '#E4CFA4' },
    error:   { bg: c.stampSoft, fg: c.stamp,  bd: '#E3B7B1' },
    neutral: { bg: c.paper,     fg: c.ink60,  bd: c.rule },
    info:    { bg: c.indigoSoft,fg: c.indigo, bd: '#B9C6E6' },
  }[state] || { bg: c.paper, fg: c.ink60, bd: c.rule };
  return (
    <span style={{
      background: t.bg, color: t.fg, border: `1px solid ${t.bd}`, fontFamily: mono,
      fontSize: 10.5, letterSpacing: '0.07em', textTransform: 'uppercase', padding: '2px 7px', whiteSpace: 'nowrap',
    }}>{children}</span>
  );
}

function Segmented({ value, onChange, options }) {
  return (
    <div className="inline-flex" style={{ border: `1px solid ${c.rule}` }}>
      {options.map((o, i) => {
        const on = o.value === value;
        return (
          <button
            key={o.value} onClick={() => onChange(o.value)}
            style={{
              fontFamily: mono, fontSize: 11, letterSpacing: '0.04em', padding: '6px 11px',
              background: on ? c.indigo : c.card, color: on ? '#fff' : c.ink60,
              border: 'none', borderLeft: i > 0 ? `1px solid ${on ? c.indigo : c.rule}` : 'none',
              cursor: 'pointer', whiteSpace: 'nowrap',
            }}>{o.label}</button>
        );
      })}
    </div>
  );
}

function Toggle({ checked, onChange, disabled }) {
  return (
    <button
      role="switch" aria-checked={checked} disabled={disabled} onClick={() => onChange(!checked)}
      className="relative shrink-0 transition-colors disabled:opacity-40"
      style={{
        width: 38, height: 20, background: checked ? c.indigo : '#CDD6DE',
        border: `1px solid ${checked ? c.indigo : c.rule}`, cursor: disabled ? 'not-allowed' : 'pointer',
      }}
    >
      <span className="absolute top-0.5 transition-all" style={{ left: checked ? 19 : 2, width: 15, height: 14, background: '#fff' }} />
    </button>
  );
}

/* Editable config field — deliberately NOT dot-leadered, to keep the
   read-only register visually distinct from things you can change. */
function Field({ label, hint, children, dirty, stacked = false }) {
  return (
    <label className={stacked ? 'flex flex-col gap-2 py-2' : 'flex items-start justify-between gap-4 py-2'} style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
      <span className="min-w-0">
        <span className="flex items-center gap-1.5" style={{ fontSize: 13, color: c.ink, fontWeight: 500 }}>
          {label}
          {dirty && <span title="Unsaved" style={{ width: 5, height: 5, borderRadius: 9, background: c.amber, display: 'inline-block' }} />}
        </span>
        {hint && <span className="block mt-0.5" style={{ fontSize: 11.5, color: c.ink40, lineHeight: 1.4 }}>{hint}</span>}
      </span>
      <span className={stacked ? '' : 'shrink-0'}>{children}</span>
    </label>
  );
}

// One cell of a horizontal form row: a label line on top (blank for buttons) and
// a fixed-height control line, so inputs, selects and buttons in the row share
// one centre line. No underline (unlike Field).
function FormSlot({ label = '', children }) {
  return (
    <div className="flex flex-col gap-1.5">
      <span style={{ fontSize: 13, color: c.ink, fontWeight: 500, lineHeight: '18px', minHeight: 18 }}>{label || ' '}</span>
      <div className="flex items-center gap-2" style={{ minHeight: 36 }}>{children}</div>
    </div>
  );
}

const DISABLED_STYLE = { opacity: 0.45, cursor: 'not-allowed' };

function NumIn({ value, onChange, suffix, w = 88, step = 1, min, max, disabled = false }) {
  return (
    <span className="inline-flex items-stretch" style={{ border: `1px solid ${c.rule}`, background: c.card, ...(disabled ? DISABLED_STYLE : {}) }}>
      <input
        type="number" value={value} step={step} min={min} max={max} disabled={disabled}
        onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
        style={{ width: w, fontFamily: mono, fontSize: 12.5, padding: '5px 8px', outline: 'none', color: c.ink, background: 'transparent', border: 'none', textAlign: 'right' }}
      />
      {suffix && <span className="flex items-center px-2" style={{ fontFamily: mono, fontSize: 10.5, color: c.ink40, background: c.paper, borderLeft: `1px solid ${c.rule}` }}>{suffix}</span>}
    </span>
  );
}

function TextIn({ value, onChange, w = 240, placeholder, type = 'text', disabled = false }) {
  return (
    <input
      type={type} value={value} placeholder={placeholder} disabled={disabled} onChange={(e) => onChange(e.target.value)}
      style={{ width: w, fontFamily: mono, fontSize: 12.5, padding: '5px 8px', outline: 'none', color: c.ink, background: c.card, border: `1px solid ${c.rule}`, ...(disabled ? DISABLED_STYLE : {}) }}
    />
  );
}

function Select({ value, onChange, options, w = 160, disabled = false }) {
  return (
    <select
      value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}
      style={{ width: w, fontFamily: mono, fontSize: 12.5, padding: '5px 8px', color: c.ink, background: c.card, border: `1px solid ${c.rule}`, outline: 'none', ...(disabled ? DISABLED_STYLE : {}) }}
    >
      {options.map((o) => <option key={o.value ?? o} value={o.value ?? o} disabled={!!o.disabled}>{o.label ?? o}</option>)}
    </select>
  );
}

// Weekday toggles (SUN..SAT). value / onChange use a comma list of lowercase keys, e.g. "mon,tue".
// `compact`: one-letter days in a single joined strip, the height of a text
// input, so it sits in line with the other fields of a toolbar row.
function WeekdayPicker({ value, onChange, disabled = false, compact = false }) {
  const days = new Set(String(value || '').split(',').map((d) => d.trim()).filter(Boolean));
  return (
    <div className={compact ? 'flex flex-nowrap' : 'flex flex-wrap gap-1'} style={disabled ? DISABLED_STYLE : undefined}>
      {WEEKDAY_OPTIONS.map(({ key, label }, i) => {
        const active = days.has(key);
        return (
          <button key={key} type="button" disabled={disabled} title={compact ? label : undefined} onClick={() => {
            const next = new Set(days);
            if (active) next.delete(key); else next.add(key);
            onChange(WEEKDAY_OPTIONS.map((w) => w.key).filter((k) => next.has(k)).join(','));
          }} style={{
            fontFamily: mono, fontSize: compact ? 12 : 11, letterSpacing: '0.08em', textTransform: 'uppercase',
            padding: compact ? '5px 0' : '4px 10px', width: compact ? 26 : undefined, lineHeight: compact ? '18px' : undefined,
            background: active ? c.ink : c.card, color: active ? '#fff' : c.ink40,
            border: `1px solid ${active ? c.ink : c.rule}`, marginLeft: compact && i > 0 ? -1 : 0,
            position: 'relative', zIndex: active ? 1 : 0, cursor: disabled ? 'not-allowed' : 'pointer',
          }}>{compact ? label.charAt(0) : label}</button>
        );
      })}
    </div>
  );
}

function Bar({ pct, tone = c.indigo, h = 4 }) {
  return (
    <div style={{ background: c.paper, height: h, border: `1px solid ${c.ruleSoft}`, width: '100%' }}>
      <div style={{ width: `${Math.min(100, Math.max(0, pct))}%`, height: '100%', background: tone }} />
    </div>
  );
}

function Empty({ icon: Icon, title, action }) {
  return (
    <div className="flex flex-col items-center justify-center py-14 text-center">
      <Icon size={22} style={{ color: c.ink40 }} />
      <p className="mt-3" style={{ fontSize: 13, color: c.ink60 }}>{title}</p>
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

/* ═══════════════════════════ PANELS ═════════════════════════════════════ */

function ServerPanel({ toast, base, adminKey }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [h, setH] = useState(null);
  const [m, setM] = useState(null);
  const [busy, setBusy] = useState(null);

  const load = useCallback(async () => {
    try {
      setH(await api.health());   // WIRE: GET /admin/health
      setM(await api.metrics());  // WIRE: GET /admin/metrics
    } catch (err) {
      toast(err.message || 'Could not reach the server');
    }
  }, [api, toast]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const t = setInterval(async () => { try { setM(await api.metrics()); } catch {} }, 15000);
    return () => clearInterval(t);
  }, [api]);

  const act = async (kind, label) => {
    setBusy(kind);
    try {
      await api.serverAction(kind); // WIRE: POST /admin/server/{kind}
      toast(label);
    } catch (err) {
      toast(err.message || `${kind} failed`);
    }
    setBusy(null);
    load();
  };

  if (!h) return <Panel code="SRV" title="Server"><Card><Empty icon={Loader2} title="Reading service status…" /></Card></Panel>;

  const stateTone = h.status === 'serving' ? 'ok' : 'error';

  return (
    <Panel
      code="SRV" title="Server" note="Cloud Run service"
      right={<Btn icon={RefreshCw} size="sm" onClick={load}>Refresh</Btn>}
    >
      {/* Vitals register — the ruled ledger line */}
      <Card style={{ marginBottom: 10 }}>
        <div className="flex items-center justify-between mb-3">
          <div className="flex items-center gap-2.5">
            <span className="relative flex" style={{ width: 8, height: 8 }}>
              <span className="absolute inline-flex w-full h-full animate-ping" style={{ background: c.seal, opacity: 0.5, borderRadius: 9 }} />
              <span className="relative inline-flex" style={{ width: 8, height: 8, background: c.seal, borderRadius: 9 }} />
            </span>
            <span style={{ fontFamily: cond, fontWeight: 700, fontSize: 17, color: c.ink }}>Serving traffic</span>
            <Pill state={stateTone}>{h.status}</Pill>
          </div>
          <Mono style={{ fontSize: 11.5, color: c.ink60 }}>up {fmtDur(h.uptimeSeconds * 1000)}</Mono>
        </div>

        <div className="grid gap-x-10 md:grid-cols-2">
          <div>
            <RegisterRow label="Revision" value={h.revision} />
            <RegisterRow label="Image" value={h.image.split('/').pop()} />
            <RegisterRow label="Region" value={h.region} />
            <RegisterRow label="Last deploy" value={fmtDateTime(h.lastDeploy, { seconds: false })} />
          </div>
          <div>
            <RegisterRow label="Instances" value={`${h.instances} active · min ${h.minInstances} / max ${h.maxInstances}`} />
            <RegisterRow label="Allocation" value={`${h.cpu} · ${h.memory}`} />
            <RegisterRow label="Requests 1h" value={m ? m.requests1h.toLocaleString('en-IN') : '—'} />
            <RegisterRow label="Latency" value={m ? `p95 ${m.p95} ms · p99 ${m.p99} ms` : '—'} />
          </div>
        </div>
      </Card>

      <div className="grid gap-3 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card>
            <SubHead>Dependency checks</SubHead>
            <div className="grid gap-x-8 sm:grid-cols-2">
              {h.checks.map((k) => (
                <div key={k.name} className="flex items-center justify-between gap-3 py-2" style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                  <span className="flex items-center gap-2" style={{ fontSize: 13, color: c.ink }}>
                    {k.state === 'ok' ? <Check size={13} style={{ color: c.seal }} /> : <AlertTriangle size={13} style={{ color: c.amber }} />}
                    {k.name}
                  </span>
                  <Mono style={{ fontSize: 11.5, color: c.ink60 }}>{k.detail}</Mono>
                </div>
              ))}
            </div>
          </Card>
        </div>

        <Card>
          <SubHead>Resource load</SubHead>
          {m && (
            <div className="space-y-3.5">
              {[['CPU', m.cpuPct], ['Memory', m.memPct], ['Error rate', m.errorRate * 10]].map(([l, v], i) => (
                <div key={l}>
                  <div className="flex justify-between mb-1.5">
                    <span style={{ fontSize: 12, color: c.ink60 }}>{l}</span>
                    <Mono style={{ fontSize: 11.5, color: c.ink }}>{i === 2 ? `${m.errorRate}%` : `${v}%`}</Mono>
                  </div>
                  <Bar pct={v} tone={i === 2 ? (m.errorRate > 2 ? c.stamp : c.seal) : c.indigo} />
                </div>
              ))}
            </div>
          )}
          <div className="mt-5 pt-4 flex flex-wrap gap-2" style={{ borderTop: `1px solid ${c.ruleSoft}` }}>
            <Btn size="sm" icon={RotateCcw} busy={busy === 'restart'} onClick={() => act('restart', 'Service restarted')}>Restart</Btn>
            <Btn size="sm" icon={Pause} busy={busy === 'pause-scheduler'} onClick={() => act('pause-scheduler', 'Scheduler state changed')}>Pause scheduler</Btn>
            <Btn size="sm" variant="danger" icon={Zap} busy={busy === 'drain'} onClick={() => act('drain', 'Sessions drained')}>Drain sessions</Btn>
          </div>
        </Card>
      </div>
    </Panel>
  );
}

function ConfigPanel({ toast, env, base, adminKey, setBase, dbUrl, setDbUrl, storageUrl, setStorageUrl, localScope, setLocalScope }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  // Connection recovery must remain usable even when the configured API is unreachable.
  const [saved, setSaved] = useState(() => ({ ...DEFAULT_CONFIG }));
  const [draft, setDraft] = useState(() => ({ ...DEFAULT_CONFIG }));
  const [configError, setConfigError] = useState('');
  const [saving, setSaving] = useState(false);
  const [urlDraft, setUrlDraft] = useState(base || '');
  const [dbDraft, setDbDraft] = useState(dbUrl || '');
  const [storageDraft, setStorageDraft] = useState(storageUrl || '');
  const [testing, setTesting] = useState(false);
  const [pushingToCloud, setPushingToCloud] = useState(false);

  useEffect(() => {
    setUrlDraft(base || ''); setDbDraft(dbUrl || ''); setStorageDraft(storageUrl || '');
  }, [base, dbUrl, storageUrl, env]);

  useEffect(() => {
    api.getConfig().then((cfg) => {
      const merged = { ...DEFAULT_CONFIG, ...cfg };
      setSaved(merged); setDraft(merged); setConfigError('');
    }) // WIRE: GET /admin/config
      .catch((err) => {
        setConfigError(err.message || 'Could not load configuration');
        toast(err.message || 'Could not load configuration');
      });
  }, [api]);

  const set = (k, v) => setDraft((d) => ({ ...d, [k]: v }));
  const isDirty = (k) => saved && draft && saved[k] !== draft[k];
  const dirtyKeys = useMemo(
    () => (saved && draft ? Object.keys(draft).filter((k) => saved[k] !== draft[k]) : []),
    [saved, draft]
  );
  const connDirty = urlDraft !== (base || '') || dbDraft !== (dbUrl || '') || storageDraft !== (storageUrl || '');

  const applyConnection = () => {
    setBase(urlDraft.trim()); setDbUrl(dbDraft.trim()); setStorageUrl(storageDraft.trim());
    toast('Connection settings updated');
  };

  const restoreLastWorking = () => {
    let restored = null;
    try {
      const all = JSON.parse(localStorage.getItem(CONNECTION_LAST_GOOD_KEY) || '{}');
      restored = all[env] || null;
    } catch {}
    if (!restored) return toast('No tested connection has been saved for this environment yet');
    const nextApi = String(restored.api || ENVS[env]?.base || '').trim();
    const nextStorage = String(restored.storage || storageDraft || '').trim();
    const nextDb = String(restored.db || dbDraft || '').trim();
    setUrlDraft(nextApi); setStorageDraft(nextStorage); setDbDraft(nextDb);
    setBase(nextApi); setStorageUrl(nextStorage); setDbUrl(nextDb);
    toast('Last tested connection restored');
  };

  // Local-only convenience: swap the three draft fields to a sensible preset without touching what's saved.
  const applyLocalPreset = (scope) => {
    setLocalScope(scope);
    if (scope === 'local') {
      setUrlDraft('http://127.0.0.1:8090');
      setDbDraft('postgresql://127.0.0.1:5432/bidmanager');
      setStorageDraft('~/BidManagerData/files');
    } else {
      setUrlDraft('http://127.0.0.1:8090');
      setDbDraft('postgresql://bm_app@10.42.0.5:5432/bidmanager');
      setStorageDraft(PRODUCTION_STORAGE_ROOT);
    }
  };

  const pushToCloud = async () => {
    setPushingToCloud(true);
    try {
      const job = await api.pushToCloud();
      toast(`Cloud push ${job.job_id || job.id || ''} queued`);
    } catch (err) { toast(err.message || 'Could not queue cloud push'); }
    setPushingToCloud(false);
  };

  const testConnection = async () => {
    setTesting(true);
    try {
      // Calls the typed URL directly, not the active env's saved base.
      await createApi(urlDraft.trim(), adminKey).health(); // WIRE: GET {urlDraft}/admin/health
      let all = {};
      try { all = JSON.parse(localStorage.getItem(CONNECTION_LAST_GOOD_KEY) || '{}'); } catch {}
      all[env] = {
        api: urlDraft.trim(), db: dbDraft.trim(), storage: storageDraft.trim(),
        verifiedAt: new Date().toISOString(),
      };
      localStorage.setItem(CONNECTION_LAST_GOOD_KEY, JSON.stringify(all));
      toast('Reached the server — looks good');
    } catch {
      toast('Could not reach that URL');
    }
    setTesting(false);
  };

  const save = async () => {
    setSaving(true);
    try {
      const next = await api.putConfig(draft); // WIRE: PUT /admin/config
      setSaved(next); setDraft(next);
      toast(`${dirtyKeys.length} setting${dirtyKeys.length === 1 ? '' : 's'} saved`);
    } catch (err) {
      toast(err.message || 'Could not save settings');
    }
    setSaving(false);
  };

  const group = (title, rows) => (
    <Card style={{ marginBottom: 10, breakInside: 'avoid' }}>
      <SubHead>{title}</SubHead>
      <div>{rows}</div>
    </Card>
  );

  return (
    <Panel
      code="CFG" title="Settings" note="Applied live — no redeploy"
      right={
        <div className="flex items-center gap-2">
          {dirtyKeys.length > 0 && <Btn size="sm" variant="ghost" onClick={() => setDraft(saved)}>Discard</Btn>}
          <Btn size="sm" variant="primary" icon={Check} disabled={dirtyKeys.length === 0} busy={saving} onClick={save}>
            {dirtyKeys.length ? `Save ${dirtyKeys.length} change${dirtyKeys.length === 1 ? '' : 's'}` : 'Saved'}
          </Btn>
        </div>
      }
    >
      {configError && (
        <div className="flex items-start gap-2 p-3 mb-4" style={{ background: c.amberSoft, border: '1px solid #E4CFA4' }}>
          <AlertTriangle size={14} style={{ color: c.amber, marginTop: 2, flexShrink: 0 }} />
          <span style={{ fontSize: 12.5, color: c.amber }}>
            Server settings could not be loaded ({configError}). Connection recovery below is still available.
          </span>
        </div>
      )}
      {draft.read_only_mode && (
        <div className="flex items-center gap-2 p-3 mb-4" style={{ background: c.amberSoft, border: `1px solid #E4CFA4` }}>
          <AlertTriangle size={14} style={{ color: c.amber }} />
          <span style={{ fontSize: 12.5, color: c.amber }}>Read-only mode is on. Scraping and writes are blocked until you turn it off.</span>
        </div>
      )}

      <Card style={{ marginBottom: 10 }}>
        <SubHead>Connection — {ENVS[env]?.label}</SubHead>
        <p style={{ fontSize: 12, color: c.ink60, lineHeight: 1.5, margin: '-4px 0 12px' }}>{ENVS[env]?.desc}</p>

        {env === 'local' && (
          <Field label="Preset" hint="Only the API has to run on this machine to develop against it — the database and documents can stay on the cloud instances everyone else uses. Either way, all three fields below stay editable.">
            <Segmented
              value={localScope}
              onChange={applyLocalPreset}
              options={[{ value: 'cloud', label: 'Server only' }, { value: 'local', label: 'Server + DB + files' }]}
            />
          </Field>
        )}

        {env === 'local' && (
          localScope === 'cloud' ? (
            <div className="py-2">
              <div className="flex items-start gap-2 p-2.5" style={{ background: c.indigoSoft, border: '1px solid #B9C6E6' }}>
                <ShieldCheck size={13} style={{ color: c.indigo, marginTop: 2, flexShrink: 0 }} />
                <span style={{ fontSize: 12, color: c.indigo, lineHeight: 1.5 }}>
                  Pointed at the shared Postgres database and Cloud Storage bucket — tenders this local server scrapes are visible to everyone else immediately.
                </span>
              </div>
            </div>
          ) : (
            <div className="py-2">
              <div className="flex items-start gap-2 p-2.5" style={{ background: c.amberSoft, border: '1px solid #E4CFA4' }}>
                <AlertTriangle size={13} style={{ color: c.amber, marginTop: 2, flexShrink: 0 }} />
                <span style={{ fontSize: 12, color: c.amber, lineHeight: 1.5 }}>
                  Pointed at a database and folder on this machine. Tenders scraped here won't reach the shared database, and nothing else can see this local storage — use Push to Cloud below to sync what's been scraped so far.
                </span>
              </div>
              <div className="pt-2">
                <Btn size="sm" variant="primary" icon={Upload} busy={pushingToCloud} onClick={pushToCloud}>Push to Cloud</Btn>
              </div>
            </div>
          )
        )}

        <Field label="Scraping server URL" hint="The Cloud Run service (or local FastAPI process) that this console and the desktop app send requests to.">
          <TextIn value={urlDraft} onChange={setUrlDraft} w={300} placeholder="https://your-service.a.run.app" />
        </Field>
        <Field label="Database URL" hint="Postgres connection string this server reads and writes tenders through.">
          <TextIn value={dbDraft} onChange={setDbDraft} w={300} placeholder="postgresql://user@host:5432/bidmanager" />
        </Field>
        <Field label="Storage / Drive URL" hint="Where downloaded tender documents live — a gs:// bucket, another cloud provider's bucket URL, or a local folder path.">
          <span className="flex items-center gap-2">
            <TextIn value={storageDraft} onChange={setStorageDraft} w={244} placeholder="gs://your-bucket" />
            {env === 'local' && localScope === 'local' && (
              // WIRE: window.bidmanagerDesktop.chooseFolder() via Electron preload
              <Btn size="sm" onClick={() => toast('Folder picker opens here')}>Browse</Btn>
            )}
          </span>
        </Field>

        <div className="flex items-center justify-end gap-2 pt-3">
          {connDirty && <span style={{ fontSize: 11.5, color: c.amber }}>Not applied yet</span>}
          <Btn size="sm" variant="ghost" icon={Clock} onClick={restoreLastWorking}>Restore last working</Btn>
          <Btn size="sm" icon={Activity} busy={testing} onClick={testConnection}>Test connection</Btn>
          <Btn size="sm" variant="primary" icon={Check} disabled={!connDirty} onClick={applyConnection}>Apply connection settings</Btn>
        </div>
      </Card>

      <div className="xl:columns-2 2xl:columns-3" style={{ columnGap: 16 }}>
          {group('Browser sessions', <>
            <Field label="Concurrent sessions" hint="Each session is one Chrome instance on the server" dirty={isDirty('max_concurrent_sessions')}>
              <NumIn value={draft.max_concurrent_sessions} onChange={(v) => set('max_concurrent_sessions', v)} min={1} />
            </Field>
            <Field label="Page load timeout" dirty={isDirty('page_load_timeout_s')}>
              <NumIn value={draft.page_load_timeout_s} onChange={(v) => set('page_load_timeout_s', v)} suffix="s" />
            </Field>
            <Field label="Download session idle timeout" hint="The download browser stays open this long between downloads so the CAPTCHA is solved once per website session; a longer gap rebuilds it and re-solves." dirty={isDirty('download_session_idle_min')}>
              <NumIn value={draft.download_session_idle_min} onChange={(v) => set('download_session_idle_min', v)} min={1} max={120} suffix="min" />
            </Field>
            <Field label="Retry attempts" hint="How many times a failed job (scrape, download, or CAPTCHA) is automatically retried before it's marked failed" dirty={isDirty('retry_attempts')}>
              <NumIn value={draft.retry_attempts} onChange={(v) => set('retry_attempts', v)} />
            </Field>
            <Field label="Backoff between retries" dirty={isDirty('retry_backoff_s')}>
              <NumIn value={draft.retry_backoff_s} onChange={(v) => set('retry_backoff_s', v)} suffix="s" />
            </Field>
            <Field label="Headless Chrome" dirty={isDirty('headless')}>
              <Toggle checked={draft.headless} onChange={(v) => set('headless', v)} />
            </Field>
            <Field label="Rotate user agent" dirty={isDirty('rotate_user_agent')}>
              <Toggle checked={draft.rotate_user_agent} onChange={(v) => set('rotate_user_agent', v)} />
            </Field>
            <Field label="Outbound IPs" hint="Portals block datacentre ranges — route through residential if fetches start failing" dirty={isDirty('proxy_pool')}>
              <Select value={draft.proxy_pool} onChange={(v) => set('proxy_pool', v)} w={150}
                options={[{ value: 'none', label: 'Direct' }, { value: 'datacenter', label: 'Datacentre' }, { value: 'residential', label: 'Residential' }]} />
            </Field>
          </>)}

          {group('Documents & storage', <>
            <Field label="Maximum file size" dirty={isDirty('max_file_size_mb')}>
              <NumIn value={draft.max_file_size_mb} onChange={(v) => set('max_file_size_mb', v)} suffix="MB" />
            </Field>
            <Field label="Accepted extensions" dirty={isDirty('allowed_extensions')}>
              <TextIn value={draft.allowed_extensions} onChange={(v) => set('allowed_extensions', v)} w={230} />
            </Field>
            <Field label="Bucket" hint="The bucket name here should match the Storage / Drive URL set in Connection above" dirty={isDirty('gcs_bucket')}>
              <TextIn value={draft.gcs_bucket} onChange={(v) => set('gcs_bucket', v)} w={230} />
            </Field>
            <Field label="Path prefix" hint="Folder inside that bucket where tender documents are organised" dirty={isDirty('storage_prefix')}>
              <TextIn value={draft.storage_prefix} onChange={(v) => set('storage_prefix', v)} w={160} />
            </Field>
            <Field label="Download link lifetime" hint="How long a signed link stays valid after a client asks for it" dirty={isDirty('signed_url_ttl_min')}>
              <NumIn value={draft.signed_url_ttl_min} onChange={(v) => set('signed_url_ttl_min', v)} suffix="min" />
            </Field>
          </>)}

          {group('Captcha solving', <>
            <Field label="AI provider" hint="Choose manual entry, a hosted AI provider, or any OpenAI-compatible vision API" dirty={isDirty('captcha_ai_provider')}>
              <Select value={draft.captcha_ai_provider} onChange={(v) => set('captcha_ai_provider', v)} w={190}
                options={[
                  { value: 'manual', label: 'Manual only' },
                  { value: 'gemini', label: 'Google Gemini' },
                  { value: 'openai', label: 'OpenAI / ChatGPT' },
                  { value: 'anthropic', label: 'Anthropic / Claude' },
                  { value: 'openai-compatible', label: 'Other compatible API' },
                ]} />
            </Field>
            {draft.captcha_ai_provider !== 'manual' && <>
              <Field label="Model ID" hint={draft.captcha_ai_provider === 'gemini' ? 'e.g. gemini-3.6-flash — the key + model are verified with a test call when you save' : 'Enter the exact vision-capable model identifier supplied by the provider'} dirty={isDirty('captcha_ai_model')}>
                <TextIn value={draft.captcha_ai_model || ''} onChange={(v) => set('captcha_ai_model', v)} w={240} placeholder={draft.captcha_ai_provider === 'gemini' ? 'gemini-3.6-flash' : 'Provider model ID'} />
              </Field>
              <Field label="API key" hint={draft.captcha_ai_api_key_set ? 'A key is already saved. Leave this blank to keep it unchanged.' : 'The key is stored server-side and is never returned to this browser.'} dirty={isDirty('captcha_ai_api_key')}>
                <TextIn value={draft.captcha_ai_api_key || ''} onChange={(v) => set('captcha_ai_api_key', v)} w={240} type="password" placeholder={draft.captcha_ai_api_key_set ? 'Saved - enter to replace' : 'Provider API key'} />
              </Field>
              <Field label="API endpoint" hint={draft.captcha_ai_provider === 'openai-compatible' ? 'Required: full chat-completions endpoint for the compatible provider' : 'Optional override; leave blank to use the provider default'} dirty={isDirty('captcha_ai_endpoint')}>
                <TextIn value={draft.captcha_ai_endpoint || ''} onChange={(v) => set('captcha_ai_endpoint', v)} w={300} placeholder="https://provider.example/v1/chat/completions" />
              </Field>
            </>}
            <Field label="Ask me when the model fails" hint="Sends the image to the Captchas screen instead of failing the job" dirty={isDirty('captcha_manual_fallback')}>
              <Toggle checked={draft.captcha_manual_fallback} onChange={(v) => set('captcha_manual_fallback', v)} />
            </Field>
            <Field label="Hand over after" hint="Failed model reads before it comes to you" dirty={isDirty('captcha_handover_after_attempts')}>
              <NumIn value={draft.captcha_handover_after_attempts} onChange={(v) => set('captcha_handover_after_attempts', v)} suffix="tries" min={1} />
            </Field>
            <Field label="Hold the session for" hint="The browser sits open this long waiting for you — longer ties up a session slot" dirty={isDirty('captcha_manual_wait_s')}>
              <NumIn value={draft.captcha_manual_wait_s} onChange={(v) => set('captcha_manual_wait_s', v)} suffix="s" />
            </Field>
            <Field label="Alert me by" dirty={isDirty('captcha_alert_channel')}>
              <Select value={draft.captcha_alert_channel} onChange={(v) => set('captcha_alert_channel', v)} w={150}
                options={[{ value: 'desktop', label: 'Desktop alert' }, { value: 'sound', label: 'Sound only' }, { value: 'email', label: 'Email' }, { value: 'none', label: 'No alert' }]} />
            </Field>
          </>)}

          {group('Job queue', <>
            <Field label="Skip tenders already in the queue" hint="Stops two sessions opening for the same tender ID" dirty={isDirty('dedupe_by_tender_id')}>
              <Toggle checked={draft.dedupe_by_tender_id} onChange={(v) => set('dedupe_by_tender_id', v)} />
            </Field>
            <Field label="Abandon a running job after" hint="Counts from the moment the job starts, not from when it was queued" dirty={isDirty('job_ttl_minutes')}>
              <NumIn value={draft.job_ttl_minutes} onChange={(v) => set('job_ttl_minutes', v)} suffix="min" />
            </Field>
            <Field label="Give up on a queued job after" hint="How long a job may wait for a free session. Keep well above the running limit so a backlog drains instead of being dropped unstarted" dirty={isDirty('job_queue_ttl_minutes')}>
              <NumIn value={draft.job_queue_ttl_minutes} onChange={(v) => set('job_queue_ttl_minutes', v)} suffix="min" step={30} />
            </Field>
            <Field label="Treat a job as stuck after" hint="No log line or progress for this long: the job is stopped, the next one runs, and it retries once the rest of the queue has finished" dirty={isDirty('job_stall_minutes')}>
              <NumIn value={draft.job_stall_minutes} onChange={(v) => set('job_stall_minutes', v)} suffix="min" />
            </Field>
            <Field label="Abort a stuck retry after" hint="If the retry also goes this long without progress, it is cancelled for good" dirty={isDirty('job_stall_retry_minutes')}>
              <NumIn value={draft.job_stall_retry_minutes} onChange={(v) => set('job_stall_retry_minutes', v)} suffix="min" />
            </Field>
            <Field label="Queue depth limit" dirty={isDirty('max_queue_depth')}>
              <NumIn value={draft.max_queue_depth} onChange={(v) => set('max_queue_depth', v)} />
            </Field>
            <Field label="Client poll interval" hint="How often the desktop app asks for job progress" dirty={isDirty('poll_interval_ms')}>
              <NumIn value={draft.poll_interval_ms} onChange={(v) => set('poll_interval_ms', v)} suffix="ms" step={100} />
            </Field>
            <Field label="Daily tender archive" hint="Archive tenders 24h+ past their closing date, once per day" dirty={isDirty('archive_daily_enabled')}>
              <Toggle checked={draft.archive_daily_enabled} onChange={(v) => set('archive_daily_enabled', v)} />
            </Field>
            <Field label="Archive run time" hint="Hour of day (IST, 0–23) to run the daily archive sweep" dirty={isDirty('archive_daily_hour')}>
              <NumIn value={draft.archive_daily_hour} onChange={(v) => set('archive_daily_hour', v)} min={0} max={23} suffix=":00 IST" />
            </Field>
            <Field stacked label="Scheduler downtime — From" hint="IST. Daily window in which automatic scraping is paused. Between From and To no jobs run; a job due in that window runs at the To time. Leave blank to run 24/7. The days below are a separate, additional full-day pause." dirty={isDirty('scheduler_downtime_from')}>
              <TextIn type="time" w={110} value={draft.scheduler_downtime_from} onChange={(v) => set('scheduler_downtime_from', v)} />
            </Field>
            <Field label="Scheduler downtime — To" dirty={isDirty('scheduler_downtime_to')}>
              <TextIn type="time" w={110} value={draft.scheduler_downtime_to} onChange={(v) => set('scheduler_downtime_to', v)} />
            </Field>
            <Field stacked label="Pause on these days" hint="IST. The scheduler is paused all day on any day picked here, regardless of the time window above. This also overrides the run days set on individual saved jobs." dirty={isDirty('scheduler_downtime_days')}>
              <WeekdayPicker value={draft.scheduler_downtime_days} onChange={(v) => set('scheduler_downtime_days', v)} />
            </Field>
          </>)}

          {group('Access', <>
            <Field label="Read-only mode" hint="Serve data but refuse every write and scrape" dirty={isDirty('read_only_mode')}>
              <Toggle checked={draft.read_only_mode} onChange={(v) => set('read_only_mode', v)} />
            </Field>
            <Field label="Require admin key" hint="Protects this console and every /admin route" dirty={isDirty('require_admin_key')}>
              <Toggle checked={draft.require_admin_key} onChange={(v) => set('require_admin_key', v)} />
            </Field>
          </>)}
      </div>
      <Card style={{ position: 'sticky', bottom: 12, marginTop: 2, boxShadow: '0 6px 18px rgba(21,32,42,0.10)' }}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span style={{ fontSize: 12.5, color: dirtyKeys.length ? c.amber : c.ink60 }}>
            {dirtyKeys.length ? `${dirtyKeys.length} unsaved setting change${dirtyKeys.length === 1 ? '' : 's'}` : 'All server settings are saved'}
          </span>
          <div className="flex items-center gap-2">
            {dirtyKeys.length > 0 && <Btn size="sm" variant="ghost" onClick={() => setDraft(saved)}>Discard</Btn>}
            <Btn size="sm" variant="primary" icon={Check} disabled={dirtyKeys.length === 0} busy={saving} onClick={save}>
              Save changes
            </Btn>
          </div>
        </div>
      </Card>
    </Panel>
  );
}

function JobsPanel({ toast, base, adminKey }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [jobs, setJobs] = useState(null);
  const [archive, setArchive] = useState([]);
  const [archiveMissing, setArchiveMissing] = useState(false);
  const [loadError, setLoadError] = useState('');
  const loadingRef = useRef(false);
  const [filter, setFilter] = useState('all');

  const load = useCallback(async () => {
    if (loadingRef.current) return;
    loadingRef.current = true;
    try {
      setLoadError('');
      const [live, cleared] = await Promise.all([
        api.jobs(),
        // Older servers have no archive: keep the queue working without it.
        api.jobsArchive().then((rows) => { setArchiveMissing(false); return rows; })
          .catch(() => { setArchiveMissing(true); return []; }),
      ]);
      setJobs(live);
      setArchive(cleared);
    } catch (err) {
      const message = err.message || 'Could not load jobs';
      setLoadError(message);
      setJobs([]);
      toast(message);
    } finally {
      loadingRef.current = false;
    } // WIRE: GET /admin/jobs
  }, [api, toast]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { const t = setInterval(load, 5000); return () => clearInterval(t); }, [load]);
  const act = async (id, kind) => {
    try {
      await api.jobAction(id, kind); // WIRE: POST /admin/jobs/{id}/{kind}
      toast(kind === 'cancel' ? `Job ${id} cancelled` : `Job ${id} queued again`);
    } catch (err) {
      toast(err.message || 'Action failed');
    }
    load();
  };

  if (!jobs) return <Panel code="JOB" title="Jobs"><Card><Empty icon={Loader2} title="Loading queue…" /></Card></Panel>;

  const counts = jobs.reduce((a, j) => ({ ...a, [j.status]: (a[j.status] || 0) + 1 }), {});
  // Failed jobs stay visible under Failed after "Clear finished" (from the archive).
  const liveIds = new Set(jobs.map((j) => j.id));
  const archivedFailed = archive.filter((j) => j.status === 'failed' && !liveIds.has(j.id));
  const failedCount = (counts.failed || 0) + archivedFailed.length;
  const picked = filter === 'all' ? jobs
    : filter === 'archive' ? archive
      : filter === 'failed' ? [...jobs.filter((j) => j.status === 'failed'), ...archivedFailed]
        : jobs.filter((j) => j.status === filter);
  // Latest first: by creation time (older servers: start/finish time); ties and
  // missing times keep the server's order reversed (it lists oldest first).
  const when = (j) => j.createdAt || j.startedAt || j.finishedAt || j.archivedAt || 0;
  const shown = picked.map((j, i) => [j, i]).sort((a, b) => (when(b[0]) - when(a[0])) || (b[1] - a[1])).map(([j]) => j);
  const tone = { running: 'info', queued: 'neutral', done: 'ok', failed: 'error', cancelled: 'neutral' };
  const filterLabel = { archive: `archive · 30 days (${archive.length})`, failed: `failed (${failedCount})` };

  return (
    <Panel
      code="JOB" title="Jobs" note="Scrape and download queue"
      right={
        <div className="flex items-center gap-2">
          <Btn size="sm" icon={Trash2} onClick={async () => {
            try { await api.jobAction(); toast(archiveMissing ? 'Finished jobs cleared' : 'Finished jobs cleared and moved to Archive'); load(); }
            catch (err) { toast(err.message || 'Could not clear jobs'); }
          }}>Clear finished</Btn>
          <Btn size="sm" icon={RefreshCw} onClick={load}>Refresh</Btn>
        </div>
      }
    >
      {loadError && (
        <Card style={{ marginBottom: 10 }}>
          <div className="flex items-center gap-2 p-3 mb-3" style={{ background: c.amberSoft, border: `1px solid #E4CFA4` }}>
            <AlertTriangle size={14} style={{ color: c.amber }} />
            <span style={{ fontSize: 12.5, color: c.amber }}>{loadError}</span>
          </div>
        </Card>
      )}
      <StatStrip items={[
        ['Running', String(counts.running || 0).padStart(2, '0'), c.indigo],
        ['Queued', String(counts.queued || 0).padStart(2, '0'), c.ink60],
        ['Finished', String(counts.done || 0).padStart(2, '0'), c.seal],
        ['Failed', String(failedCount).padStart(2, '0'), c.stamp],
      ]} />

      <div className="flex flex-wrap gap-1.5 mb-3">
        {['all', 'running', 'queued', 'done', 'failed', 'archive'].map((f) => (
          <button key={f} onClick={() => setFilter(f)}
            style={{
              fontFamily: mono, fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', padding: '4px 10px',
              background: filter === f ? c.ink : c.card, color: filter === f ? '#fff' : c.ink60,
              border: `1px solid ${filter === f ? c.ink : c.rule}`, cursor: 'pointer',
            }}>{filterLabel[f] || f}</button>
        ))}
      </div>

      <Card pad={false}>
        {filter === 'archive' && archiveMissing ? (
          <Empty icon={Layers} title="This server has no job archive yet. Deploy the latest server to keep cleared jobs for 30 days." />
        ) : shown.length === 0 ? (
          <Empty icon={Layers} title={filter === 'archive' ? 'No cleared jobs in the last 30 days.' : 'Nothing in this state right now.'} />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full" style={{ borderCollapse: 'collapse' }}>
              <thead>
                <tr style={{ background: c.paper }}>
                  {['Job', 'Tender ID', 'Portal', 'Task', 'State', 'Progress', filter === 'archive' ? 'Finished' : 'Elapsed', ''].map((th) => (
                    <th key={th} className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>{th}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shown.map((j) => (
                  <tr key={`${j.archived ? 'a' : 'l'}-${j.id}`} style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                    <td className="px-3 py-2">
                      <Mono style={{ fontSize: 12, color: c.ink60 }}>{j.id}</Mono>
                      {j.archived && filter !== 'archive' && <div style={{ marginTop: 2 }}><Pill state="neutral">archived</Pill></div>}
                    </td>
                    <td className="px-3 py-2">
                      <Mono style={{ fontSize: 12.5, color: c.ink }}>{j.tenderId}</Mono>
                      {j.error && <div style={{ fontSize: 11.5, color: c.stamp, marginTop: 2 }}>{j.error}</div>}
                    </td>
                    <td className="px-3 py-2" style={{ fontSize: 12.5, color: c.ink }}>{j.portal}</td>
                    <td className="px-3 py-2" style={{ fontSize: 12.5, color: c.ink60 }}>{j.kind}</td>
                    <td className="px-3 py-2"><Pill state={tone[j.status]}>{j.status}</Pill></td>
                    <td className="px-3 py-2" style={{ minWidth: 110 }}>
                      <div className="flex items-center gap-2">
                        <Bar pct={j.progress} tone={j.status === 'failed' ? c.stamp : j.status === 'done' ? c.seal : c.indigo} />
                        <Mono style={{ fontSize: 11, color: c.ink60 }}>{j.progress}%</Mono>
                      </div>
                    </td>
                    <td className="px-3 py-2"><Mono style={{ fontSize: 11.5, color: c.ink60 }}>{
                      j.archived
                        ? (j.finishedAt || j.archivedAt ? fmtDateTime(j.finishedAt || j.archivedAt) : '—')
                        : (j.startedAt ? fmtDur(Date.now() - j.startedAt) : '—')
                    }</Mono></td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      {j.status === 'running' || j.status === 'queued' ? (
                        <Btn size="sm" variant="danger" onClick={() => act(j.id, 'cancel')}>Cancel</Btn>
                      ) : j.status === 'failed' ? (
                        <Btn size="sm" icon={RotateCcw} onClick={() => act(j.id, 'retry')}>Retry</Btn>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </Panel>
  );
}

function ScraperPanel({ toast, base, adminKey }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [websites, setWebsites] = useState([]);
  const [websiteId, setWebsiteId] = useState('');
  const [organizations, setOrganizations] = useState([]);
  const [tenders, setTenders] = useState([]);
  const [selectedOrgs, setSelectedOrgs] = useState(new Set());
  const [selectedTenders, setSelectedTenders] = useState(new Set());
  const [orgSearch, setOrgSearch] = useState('');
  const [tenderSearch, setTenderSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState('');
  const [starting, setStarting] = useState(false);
  const [repeatInterval, setRepeatInterval] = useState(3);
  const [repeatUnit, setRepeatUnit] = useState('hours');
  const [ownerName, setOwnerName] = useState(() => localStorage.getItem('bidmanager.admin.owner.v1') || 'default');
  const [savedJobs, setSavedJobs] = useState([]);
  const [suppressedSites, setSuppressedSites] = useState([]);
  const [expandedJobId, setExpandedJobId] = useState(null);
  const [expandedJobView, setExpandedJobView] = useState(null);
  const [jobScopeById, setJobScopeById] = useState({});
  const [jobScopeLoading, setJobScopeLoading] = useState(null);
  const [jobName, setJobName] = useState('');
  const [jobType, setJobType] = useState('scrape');
  const [hideExistingOrgs, setHideExistingOrgs] = useState(false);
  const [hideExistingTenders, setHideExistingTenders] = useState(false);
  const [addingWebsite, setAddingWebsite] = useState(false);
  const [editingWebsiteId, setEditingWebsiteId] = useState(null);
  const [newWebsiteName, setNewWebsiteName] = useState('');
  const [newWebsiteUrl, setNewWebsiteUrl] = useState('');
  const [newWebsiteStatusUrl, setNewWebsiteStatusUrl] = useState('');
  const [newWebsitePortalType, setNewWebsitePortalType] = useState('');
  const [editingJobId, setEditingJobId] = useState(null);
  const [editingJobOwner, setEditingJobOwner] = useState(null);
  const [editingJobOriginal, setEditingJobOriginal] = useState(null);
  const [selectedSavedJobId, setSelectedSavedJobId] = useState(null);
  const [savedJobScheduleMode, setSavedJobScheduleMode] = useState('manual');
  const [savedJobScheduleAt, setSavedJobScheduleAt] = useState(() => toDateTimeLocal());
  const [addingJob, setAddingJob] = useState(false);
  const [jobRunDays, setJobRunDays] = useState(DEFAULT_RUN_DAYS);

  useEffect(() => {
    api.websites().then((rows) => {
      const next = Array.isArray(rows) ? rows : [];
      setWebsites(next);
      setWebsiteId((current) => current || String(next[0]?.id || ''));
    }).catch((err) => toast(err.message || 'Could not load websites'));
  }, [api, toast]);

  const loadDataFor = useCallback(async (wid) => {
    if (!wid) return { orgs: [], tenders: [] };
    setLoading(true);
    try {
      const [orgRows, tenderRows] = await Promise.all([
        api.organizations(wid), api.tenders(wid),
      ]);
      const orgs = Array.isArray(orgRows) ? orgRows : [];
      const tenderList = Array.isArray(tenderRows) ? tenderRows : [];
      setOrganizations(orgs);
      setTenders(tenderList);
      return { orgs, tenders: tenderList };
    } catch (err) {
      toast(err.message || 'Could not load organizations and tenders');
      return { orgs: [], tenders: [] };
    } finally {
      setLoading(false);
    }
  }, [api, toast]);

  const loadData = useCallback(() => loadDataFor(websiteId), [loadDataFor, websiteId]);

  useEffect(() => { loadData(); }, [loadData]);

  // Keep the org selection consistent with the current list on every reload
  // (e.g. after a refresh scrape): drop ids whose row is gone. Bails without a
  // setState when nothing changed so it can't loop.
  useEffect(() => {
    const orgIdSet = new Set(organizations.map((o) => o.id));
    setSelectedOrgs((current) => {
      const next = new Set();
      current.forEach((id) => { if (orgIdSet.has(id)) next.add(id); });
      if (next.size === current.size) return current;
      return next;
    });
  }, [organizations]);

  const loadSavedJobs = useCallback(async () => {
    try {
      // '*' returns every owner — admin jobs + the auto-managed "(bookmarks)" ones.
      const jobs = await api.savedCustomJobs('*');
      setSavedJobs(jobs.slice().sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0)));
    } catch (err) { toast(err.message || 'Could not load saved jobs'); }
  }, [api, toast]);

  const toggleJobScope = async (job, view) => {
    if (expandedJobId === job.id && expandedJobView === view) {
      setExpandedJobId(null); setExpandedJobView(null);
      return;
    }
    setExpandedJobId(job.id); setExpandedJobView(view);
    if (jobScopeById[job.id]) return;
    setJobScopeLoading(job.id);
    try {
      const scope = await api.savedCustomJobScope(job.id);
      setJobScopeById((prev) => ({ ...prev, [job.id]: scope }));
    } catch (err) { toast(err.message || 'Could not load job scope'); }
    setJobScopeLoading(null);
  };

  const loadSuppressedSites = useCallback(async () => {
    try {
      setSuppressedSites(await api.bookmarkScrapeSuppressed());
    } catch { /* endpoint may be missing on an old backend — non-fatal */ }
  }, [api]);

  useEffect(() => {
    localStorage.setItem('bidmanager.admin.owner.v1', ownerName);
    loadSavedJobs();
    loadSuppressedSites();
  }, [ownerName, loadSavedJobs, loadSuppressedSites]);

  const changeWebsite = (nextWebsiteId) => {
    setWebsiteId(nextWebsiteId);
  };

  const closeWebsiteForm = () => {
    setAddingWebsite(false);
    setEditingWebsiteId(null);
    setNewWebsiteName('');
    setNewWebsiteUrl('');
    setNewWebsiteStatusUrl('');
    setNewWebsitePortalType('');
  };

  const startEditWebsite = () => {
    const website = websites.find((w) => String(w.id) === String(websiteId));
    if (!website) return;
    setEditingWebsiteId(website.id);
    setNewWebsiteName(website.name || '');
    setNewWebsiteUrl(website.url || '');
    setNewWebsiteStatusUrl(website.status_url || '');
    setAddingWebsite(true);
  };

  const saveWebsite = async () => {
    const name = newWebsiteName.trim();
    const url = newWebsiteUrl.trim();
    if (!name || !url) return toast('Enter both a name and a tenders-by-organisation URL');
    setBusy('add-website');
    try {
      const saved = editingWebsiteId
        ? await api.updateWebsite(editingWebsiteId, name, url, newWebsiteStatusUrl.trim())
        : await api.createWebsite(name, url, newWebsiteStatusUrl.trim(), newWebsitePortalType);
      const rows = await api.websites();
      setWebsites(Array.isArray(rows) ? rows : []);
      setWebsiteId(String(saved.id));
      closeWebsiteForm();
      toast(editingWebsiteId ? `Website "${name}" updated` : `Website "${name}" added`);
    } catch (err) { toast(err.message || (editingWebsiteId ? 'Could not update website' : 'Could not add website')); }
    setBusy('');
  };

  const deleteWebsite = async () => {
    const website = websites.find((w) => String(w.id) === String(websiteId));
    if (!website) return;
    if (!window.confirm(`Delete "${website.name}"? This removes all its organizations, tenders and downloaded-file records. This cannot be undone.`)) return;
    setBusy('delete-website');
    try {
      await api.deleteWebsite(website.id);
      const rows = await api.websites();
      const next = Array.isArray(rows) ? rows : [];
      setWebsites(next);
      setWebsiteId(String(next[0]?.id || ''));
      if (editingWebsiteId === website.id) closeWebsiteForm();
      toast(`Website "${website.name}" deleted`);
    } catch (err) { toast(err.message || 'Could not delete website'); }
    setBusy('');
  };

  const toggle = (setter, value) => setter((current) => {
    const next = new Set(current);
    next.has(value) ? next.delete(value) : next.add(value);
    return next;
  });

  const runPortalScraper = async () => {
    if (!websiteId) return;
    setStarting(true);
    try {
      const job = await api.startScrape(websiteId, true);
      toast(`Scrape job ${job.job_id || job.id || ''} queued`);
    } catch (err) { toast(err.message || 'Could not start scraper'); }
    setStarting(false);
  };

  const queueScrape = async () => {
    const currentOrgIds = organizations.filter((org) => selectedOrgs.has(org.id)).map((org) => org.id);
    if (currentOrgIds.length === 0) return;
    setBusy('scrape-selected');
    try {
      const job = await api.scrapeOrganizations(websiteId, currentOrgIds, false);
      toast(`Scrape job ${job.job_id || job.id || ''} queued`);
    } catch (err) { toast(err.message || 'Could not queue scrape'); }
    setBusy('');
  };

  const queueTenderRefresh = async () => {
    const currentTenderIds = tenders.filter((tender) => selectedTenders.has(tender.id)).map((tender) => tender.id);
    if (currentTenderIds.length === 0) return;
    setBusy('refresh-selected');
    try {
      const job = await api.refreshTenders(websiteId, currentTenderIds);
      toast(`Tender refresh ${job.job_id || job.id || ''} queued`);
    } catch (err) { toast(err.message || 'Could not queue tender refresh'); }
    setBusy('');
  };

  const queueDownload = async () => {
    const currentTenderIds = tenders.filter((tender) => selectedTenders.has(tender.id)).map((tender) => tender.id);
    if (currentTenderIds.length === 0) return;
    setBusy('download-selected');
    try {
      const job = await api.downloadTenders(websiteId, currentTenderIds, false, 'auto');
      toast(`Download job ${job.job_id || job.id || ''} queued`);
    } catch (err) { toast(err.message || 'Could not queue downloads'); }
    setBusy('');
  };

  const saveNamedJob = async (asNew = false) => {
    const owner = ownerName.trim();
    const name = jobName.trim();
    if (!owner || !name) return toast('Enter both user/owner and job name');
    const useEdit = editingJobId && !asNew;
    const wholeSite = jobType === 'website';
    // While editing, an empty selection keeps the job's saved organizations /
    // tenders, so a rename (or schedule change) works even when the saved rows
    // aren't in the loaded lists.
    const keepOrgs = editingJobId && selectedOrgs.size === 0 ? (editingJobOriginal?.org_ids || []) : [...selectedOrgs];
    const keepTenders = editingJobId && selectedTenders.size === 0 ? (editingJobOriginal?.tender_ids || []) : [...selectedTenders];
    // Entire website: every org on the site. A non-empty org list is what makes
    // the server refresh the org list and then scrape every org one by one.
    const allOrgIds = organizations.map((org) => org.id);
    if (wholeSite && allOrgIds.length === 0) return toast('No organizations for this website yet. Press Run above to load them first.');
    if (jobType === 'scrape' && keepOrgs.length === 0) return toast('Select at least one organization');
    if (jobType === 'download' && keepTenders.length === 0) return toast('Select at least one tender');
    const scheduledForAt = savedJobScheduleMode === 'manual' ? 0 : new Date(savedJobScheduleAt).getTime() / 1000;
    if (savedJobScheduleMode !== 'manual' && (!Number.isFinite(scheduledForAt) || scheduledForAt <= Date.now() / 1000)) {
      return toast('Choose a scheduled date and time in the future');
    }
    const intervalMinutes = (Number(repeatInterval) || 0) * ({ minutes: 1, hours: 60, days: 1440 }[repeatUnit] || 1);
    if (savedJobScheduleMode === 'interval' && intervalMinutes <= 0) return toast('Enter a positive repeat interval');
    const runDays = jobRunDays.split(',').filter(Boolean);
    if (savedJobScheduleMode === 'interval' && runDays.length === 0) return toast('Pick at least one run day');
    setBusy('save-custom');
    try {
      const saved = await api.saveCustomJob({
        owner_name: useEdit ? (editingJobOwner || owner) : owner, name, website_id: Number(websiteId),
        job_type: wholeSite ? 'scrape' : jobType,
        org_ids: wholeSite ? allOrgIds : keepOrgs,
        tender_ids: keepTenders,
        all_organizations: wholeSite,
        download_mode: 'auto', schedule_enabled: savedJobScheduleMode !== 'manual',
        schedule_mode: savedJobScheduleMode,
        interval_minutes: savedJobScheduleMode === 'interval' ? intervalMinutes : 0,
        scheduled_for_at: scheduledForAt,
        run_days: runDays.length ? runDays : undefined,
      }, useEdit ? editingJobId : null);
      const savedId = Number(saved.id || (useEdit ? editingJobId : 0));
      const savedName = saved.name || name;
      if (useEdit) {
        toast('Saved job updated');
      } else {
        toast(savedName !== name ? `Saved as "${savedName}"` : 'Custom job saved');
        setEditingJobId(null);
        closeAddForm();
      }
      if (useEdit) setEditingJobId(savedId);
      setSelectedSavedJobId(savedId);
      await loadSavedJobs();
    } catch (err) { toast(err.message || 'Could not save custom job'); }
    setBusy('');
  };

  const editSavedJob = async (job) => {
    setAddingJob(false);
    setEditingJobId(job.id);
    setEditingJobOwner(job.owner_name);
    setSelectedSavedJobId(job.id);
    setJobName(job.name);
    setEditingJobOriginal({ org_ids: job.org_ids || [], tender_ids: job.tender_ids || [] });
    setJobRunDays((job.run_days && job.run_days.length ? job.run_days : DEFAULT_RUN_DAYS.split(',')).join(','));
    setJobType(job.job_type === 'both' ? 'download' : job.all_organizations ? 'website' : (job.job_type || 'scrape'));
    setSavedJobScheduleMode(job.schedule_mode || (job.schedule_enabled ? 'interval' : 'manual'));
    setSavedJobScheduleAt(toDateTimeLocal(job.next_run_at || job.scheduled_for_at || undefined));
    const minutes = Number(job.interval_minutes) || 180;
    if (minutes % 1440 === 0) {
      setRepeatInterval(minutes / 1440);
      setRepeatUnit('days');
    } else if (minutes % 60 === 0) {
      setRepeatInterval(minutes / 60);
      setRepeatUnit('hours');
    } else {
      setRepeatInterval(minutes);
      setRepeatUnit('minutes');
    }
    // Load this job's website data first, then pre-check the rows it targets so
    // they can be unchecked to trim the job. Only ids with a visible row are
    // kept (all orgs load; tenders are the active set).
    const wid = String(job.website_id);
    setWebsiteId(wid);
    const { orgs, tenders: tenderRows } = await loadDataFor(wid);
    const orgRowIds = new Set(orgs.map((o) => o.id));
    const tenderRowIds = new Set(tenderRows.map((t) => t.id));
    setSelectedOrgs(new Set((job.org_ids || []).filter((id) => orgRowIds.has(id))));
    setSelectedTenders(new Set((job.tender_ids || []).filter((id) => tenderRowIds.has(id))));
  };

  const runSavedJob = async (job) => {
    setBusy(`run-${job.id}`);
    try {
      const queued = await api.runSavedCustomJob(job.id, job.owner_name || ownerName.trim());
      toast(`Job ${queued.job_id || ''} queued`);
      await loadSavedJobs();
    } catch (err) { toast(err.message || 'Could not run saved job'); }
    setBusy('');
  };

  const deleteSavedJob = async (job) => {
    if (job.created_by === 'user' && !window.confirm(`Delete "${job.name}"? Bookmark auto-scrape for this website stays OFF until you press Resume.`)) return;
    setBusy(`delete-${job.id}`);
    try {
      await api.deleteSavedCustomJob(job.id, job.owner_name || ownerName.trim());
      // Remaining jobs are auto-renumbered on the server, so any cached id
      // (edit target / selection) can now point at a different row — reset.
      setEditingJobId(null); setEditingJobOwner(null); setJobName(''); setSelectedSavedJobId(null);
      toast('Saved job deleted');
      await Promise.all([loadSavedJobs(), loadSuppressedSites()]);
    } catch (err) { toast(err.message || 'Could not delete saved job'); }
    setBusy('');
  };

  const toggleJobSchedule = async (job) => {
    setBusy(`sched-${job.id}`);
    try {
      await api.savedJobSetSchedule(job.id, !job.schedule_enabled);
      toast(job.schedule_enabled ? 'Job paused' : 'Job resumed');
      await loadSavedJobs();
    } catch (err) { toast(err.message || 'Could not change schedule'); }
    setBusy('');
  };

  const resumeBookmarkSite = async (site) => {
    setBusy(`resume-${site.website_id}`);
    try {
      await api.bookmarkScrapeResume(site.website_id);
      toast('Bookmark auto-scrape resumed');
      await Promise.all([loadSavedJobs(), loadSuppressedSites()]);
    } catch (err) { toast(err.message || 'Could not resume'); }
    setBusy('');
  };

  const orgNeedle = orgSearch.trim().toLowerCase();
  const tenderNeedle = tenderSearch.trim().toLowerCase();
  // Which orgs/tenders are already part of another saved job. While editing, the
  // job being edited doesn't count as "another" job.
  const { orgJobs, tenderJobs } = useMemo(() => {
    // Recurring = interval-type job, whether currently running or paused.
    const isRecurring = (job) => job.schedule_mode === 'interval'
      || (job.schedule_mode !== 'once' && Number(job.interval_minutes) > 0);
    const orgMap = new Map();
    const tenderMap = new Map();
    const add = (map, id, job) => {
      const entry = map.get(id) || { names: [], recurring: false };
      entry.names.push(job.name);
      entry.recurring = entry.recurring || isRecurring(job);
      map.set(id, entry);
    };
    savedJobs.forEach((job) => {
      if (job.id === editingJobId) return;
      (job.org_ids || []).forEach((id) => add(orgMap, id, job));
      (job.tender_ids || []).forEach((id) => add(tenderMap, id, job));
    });
    return { orgJobs: orgMap, tenderJobs: tenderMap };
  }, [savedJobs, editingJobId]);
  const shownOrgs = organizations.filter((org) => (!orgNeedle || String(org.name || '').toLowerCase().includes(orgNeedle))
    && !(hideExistingOrgs && orgJobs.get(org.id)?.recurring && !selectedOrgs.has(org.id)));
  const shownTenders = tenders.filter((tender) => (!tenderNeedle || [tender.tender_id, tender.title, tender.org_chain]
    .some((value) => String(value || '').toLowerCase().includes(tenderNeedle)))
    && !(hideExistingTenders && tenderJobs.get(tender.id)?.recurring && !selectedTenders.has(tender.id)));
  const currentSelectedOrgCount = organizations.filter((org) => selectedOrgs.has(org.id)).length;
  const currentSelectedTenderCount = tenders.filter((tender) => selectedTenders.has(tender.id)).length;
  const selectionReady = jobType === 'website' ? organizations.length > 0 : jobType === 'scrape' ? selectedOrgs.size > 0 : selectedTenders.size > 0;
  const formActive = addingJob || Boolean(editingJobId);
  const hasAnySelection = selectedOrgs.size > 0 || selectedTenders.size > 0;
  const closeAddForm = () => {
    setAddingJob(false);
    setJobName('');
    setSelectedOrgs(new Set());
    setSelectedTenders(new Set());
    setSavedJobScheduleMode('manual');
    setJobRunDays(DEFAULT_RUN_DAYS);
  };
  const repeatLabel = (minutes) => {
    const value = Number(minutes) || 0;
    if (value % 1440 === 0) return `${value / 1440} day${value === 1440 ? '' : 's'}`;
    if (value % 60 === 0) return `${value / 60} hour${value === 60 ? '' : 's'}`;
    return `${value} minute${value === 1 ? '' : 's'}`;
  };
  const runDaysLabel = (days) => {
    const list = Array.isArray(days) ? days : [];
    if (list.length === 0 || list.length === 7) return '';
    if (list.join(',') === DEFAULT_RUN_DAYS) return ' · Mon–Sat';
    const cap = (d) => d.charAt(0).toUpperCase() + d.slice(1);
    return ` · ${list.map(cap).join(' ')}`;
  };
  const savedJobScheduleLabel = (job) => {
    const mode = job.schedule_mode || (job.schedule_enabled ? 'interval' : 'manual');
    if (mode === 'once') {
      return job.schedule_enabled && job.next_run_at
        ? `once · ${fmtDateTime(job.next_run_at * 1000)}`
        : 'once · completed';
    }
    if (mode === 'interval' && job.schedule_enabled) return `every ${repeatLabel(job.interval_minutes)}${runDaysLabel(job.run_days)}`;
    return 'run manually';
  };

  return (
    <Panel
      code="SCR" title="Scraper" note="Organizations, tenders and custom jobs"
      right={<Btn size="sm" icon={RefreshCw} busy={loading} disabled={!websiteId} onClick={loadData}>Refresh</Btn>}
    >
      <Card style={{ marginBottom: 10 }}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <SubHead>Run scraper</SubHead>
            <div style={{ fontSize: 12, color: c.ink60 }}>Refresh the organization list for the selected portal.</div>
          </div>
          <div className="flex items-center gap-2">
            <Select value={websiteId} onChange={changeWebsite} w={210} options={websites.map((website) => ({ value: String(website.id), label: website.name }))} />
            <Btn variant="primary" icon={Play} busy={starting} disabled={!websiteId} onClick={runPortalScraper}>Run</Btn>
            <Btn size="sm" variant="ghost" icon={Pencil} disabled={!websiteId} onClick={startEditWebsite}>Edit</Btn>
            <Btn size="sm" variant="danger" icon={Trash2} busy={busy === 'delete-website'} disabled={!websiteId} onClick={deleteWebsite}>Delete</Btn>
            <Btn size="sm" variant="ghost" icon={Plus} onClick={() => {
              if (addingWebsite) { closeWebsiteForm(); return; }
              setEditingWebsiteId(null);
              setNewWebsiteName(''); setNewWebsiteUrl(''); setNewWebsiteStatusUrl('');
              setAddingWebsite(true);
            }}>Add website</Btn>
          </div>
        </div>
        {addingWebsite && (
          <div className="flex flex-wrap items-center gap-2 mt-3 pt-3" style={{ borderTop: `1px solid ${c.rule}` }}>
            <TextIn value={newWebsiteName} onChange={setNewWebsiteName} w={160} placeholder="Website name" />
            <TextIn value={newWebsiteUrl} onChange={setNewWebsiteUrl} w={320} placeholder="Tenders-by-organisation URL" />
            <TextIn value={newWebsiteStatusUrl} onChange={setNewWebsiteStatusUrl} w={260} placeholder="Status-check URL (optional)" />
            {!editingWebsiteId && (
              <Select value={newWebsitePortalType} onChange={setNewWebsitePortalType} w={170} options={[
                { value: '', label: 'Portal: auto-detect' },
                { value: 'nic', label: 'NIC GePNIC' },
                { value: 'nprocure', label: 'nProcure (Gujarat)' },
              ]} />
            )}
            <Btn size="sm" variant="primary" busy={busy === 'add-website'} disabled={!newWebsiteName.trim() || !newWebsiteUrl.trim()} onClick={saveWebsite}>{editingWebsiteId ? 'Save' : 'Create'}</Btn>
            <Btn size="sm" variant="ghost" onClick={closeWebsiteForm}>Cancel</Btn>
          </div>
        )}
      </Card>
      <Card pad={false} style={{ position: 'sticky', top: 52, zIndex: 5, marginBottom: 10, boxShadow: '0 6px 18px rgba(21,32,42,0.10)' }}>
        <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-3" style={{ borderBottom: `1px solid ${c.rule}` }}>
          <div>
            <SubHead>Saved custom jobs</SubHead>
            <div style={{ fontSize: 12, color: c.ink60 }}>Save the current selection, run it manually, or schedule it for a specific time.</div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <TextIn value={ownerName} onChange={setOwnerName} w={110} placeholder="User / owner" disabled={!formActive} />
            <TextIn value={jobName} onChange={setJobName} w={160} placeholder="Custom job name" disabled={!formActive} />
            <Select value={jobType} onChange={setJobType} w={150} disabled={!formActive} options={[
              { value: 'scrape', label: 'Selected orgs' },
              { value: 'website', label: 'Entire website' },
              { value: 'download', label: 'Download' },
            ]} />
            <Select value={savedJobScheduleMode} onChange={setSavedJobScheduleMode} w={118} disabled={!formActive} options={[
              { value: 'manual', label: 'Manual' },
              { value: 'once', label: 'Run once at' },
              { value: 'interval', label: 'Repeat' },
            ]} />
            {savedJobScheduleMode !== 'manual' && <TextIn type="datetime-local" value={savedJobScheduleAt} onChange={setSavedJobScheduleAt} w={178} disabled={!formActive} />}
            {savedJobScheduleMode === 'interval' && <>
              <NumIn value={repeatInterval} onChange={setRepeatInterval} min={1} w={56} disabled={!formActive} />
              <Select value={repeatUnit} onChange={setRepeatUnit} w={90} disabled={!formActive} options={[
                { value: 'minutes', label: 'Minutes' },
                { value: 'hours', label: 'Hours' },
                { value: 'days', label: 'Days' },
              ]} />
              <span title="Days this job may run (IST). The global 'Pause on these days' setting overrides this.">
                <WeekdayPicker compact value={jobRunDays} onChange={setJobRunDays} disabled={!formActive} />
              </span>
            </>}
            {editingJobId ? (
              <>
                <Btn size="sm" busy={busy === 'save-custom'} disabled={!jobName.trim()} onClick={() => saveNamedJob(false)}>Update</Btn>
                <Btn size="sm" busy={busy === 'save-custom'} disabled={!jobName.trim()} onClick={() => saveNamedJob(true)}>Save as new</Btn>
              </>
            ) : !addingJob ? (
              <Btn size="sm" icon={Plus} onClick={() => setAddingJob(true)}>Add</Btn>
            ) : hasAnySelection || jobType === 'website' ? (
              <Btn size="sm" variant="primary" busy={busy === 'save-custom'} onClick={() => saveNamedJob(false)}>Save</Btn>
            ) : (
              <Btn size="sm" icon={X} onClick={closeAddForm}>Close</Btn>
            )}
            <Btn size="sm" variant="primary" icon={Play} busy={selectedSavedJobId && busy === `run-${selectedSavedJobId}`} disabled={!selectedSavedJobId} onClick={() => runSavedJob({ id: selectedSavedJobId })}>Run</Btn>
            {editingJobId && <Btn size="sm" variant="ghost" onClick={() => { setEditingJobId(null); setEditingJobOwner(null); setSelectedSavedJobId(null); setJobName(''); }}>Close edit</Btn>}
          </div>
        </div>
        {editingJobId && <div className="flex items-center px-3 py-2" style={{ background: c.paper }}><Pill state="info">editing #{editingJobId}</Pill></div>}
      </Card>

      <Card pad={false} style={{ marginBottom: 10 }}>
        {savedJobs.length === 0 ? <Empty icon={Clock} title="No saved jobs yet." /> : (
          <div className="overflow-x-auto">
            <table className="w-full" style={{ borderCollapse: 'collapse' }}>
              <thead><tr style={{ background: c.paper }}>
                {['Name', 'Type', 'Created by', 'Scope', 'Schedule', 'Last / next run', ''].map((th) => <th key={th} className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>{th}</th>)}
              </tr></thead>
              <tbody>{savedJobs.map((job) => { const isUser = job.created_by === 'user'; const scope = jobScopeById[job.id]; return (
              <React.Fragment key={job.id}>
              <tr style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                <td className="px-3 py-2"><span style={{ fontSize: 12.5, color: c.ink }}><Mono style={{ fontSize: 11, color: c.ink40 }}>#{job.id}</Mono> {job.name}</span></td>
                <td className="px-3 py-2"><Pill state={job.job_type === 'scrape' ? 'info' : 'ok'}>{job.job_type}</Pill></td>
                <td className="px-3 py-2"><Pill state={isUser ? 'ok' : 'neutral'}>{isUser ? 'User' : 'Admin'}</Pill></td>
                <td className="px-3 py-2" style={{ fontSize: 11.5, color: c.ink60 }}>
                  <div className="flex items-center gap-1 flex-wrap">
                    {job.job_type !== 'download' && (
                      <button onClick={() => toggleJobScope(job, 'orgs')} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: 'none', border: 'none', padding: 0, font: 'inherit', color: expandedJobId === job.id && expandedJobView === 'orgs' ? c.ink : c.ink60, cursor: 'pointer' }}>
                        {expandedJobId === job.id && expandedJobView === 'orgs' ? <ChevronDown size={13} style={{ color: c.ink40 }} /> : <ChevronRight size={13} style={{ color: c.ink40 }} />}
                        {job.all_organizations ? (job.org_ids.length ? 'Entire website · all orgs' : 'Website · refresh orgs only') : `${job.org_ids.length} organizations`}
                      </button>
                    )}
                    {job.job_type !== 'download' && job.job_type !== 'scrape' && <span>·</span>}
                    {job.job_type !== 'scrape' && (
                      <button onClick={() => toggleJobScope(job, 'tenders')} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: 'none', border: 'none', padding: 0, font: 'inherit', color: expandedJobId === job.id && expandedJobView === 'tenders' ? c.ink : c.ink60, cursor: 'pointer' }}>
                        {expandedJobId === job.id && expandedJobView === 'tenders' ? <ChevronDown size={13} style={{ color: c.ink40 }} /> : <ChevronRight size={13} style={{ color: c.ink40 }} />}
                        {`${job.tender_ids.length} tenders`}
                      </button>
                    )}
                  </div>
                </td>
                <td className="px-3 py-2"><Pill state={job.schedule_enabled ? 'info' : 'neutral'}><span style={{ display: 'inline-block', minWidth: 104, textAlign: 'center' }}>{savedJobScheduleLabel(job)}</span></Pill></td>
                <td className="px-3 py-2"><Mono style={{ fontSize: 10.5, color: c.ink60 }}>{job.last_run_at ? fmtDateTime(job.last_run_at * 1000) : 'Never'}<br />{job.schedule_enabled && job.next_run_at ? `Next: ${fmtDateTime(job.next_run_at * 1000)}` : ''}</Mono></td>
                <td className="px-3 py-2 text-right whitespace-nowrap"><div className="inline-flex gap-1.5">
                  {isUser ? (
                    <>
                      <Btn size="sm" busy={busy === `sched-${job.id}`} onClick={() => toggleJobSchedule(job)}>{job.schedule_enabled ? 'Pause' : 'Resume'}</Btn>
                      <Btn size="sm" variant="primary" icon={Play} busy={busy === `run-${job.id}`} onClick={() => runSavedJob(job)}>Run once</Btn>
                    </>
                  ) : (
                    <>
                      <Btn size="sm" onClick={() => editSavedJob(job)}>Edit</Btn>
                      <Btn size="sm" variant="primary" icon={Play} busy={busy === `run-${job.id}`} onClick={() => runSavedJob(job)}>Run once</Btn>
                    </>
                  )}
                  <Btn size="sm" variant="danger" icon={Trash2} busy={busy === `delete-${job.id}`} onClick={() => deleteSavedJob(job)}>Delete</Btn>
                </div></td>
              </tr>
              {expandedJobId === job.id && (
                <tr style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                  <td colSpan={7} className="px-3 py-3" style={{ background: c.paper }}>
                    {jobScopeLoading === job.id ? (
                      <span style={{ fontSize: 12, color: c.ink40 }}>Loading…</span>
                    ) : !scope ? (
                      <span style={{ fontSize: 12, color: c.ink40 }}>Could not load scope.</span>
                    ) : expandedJobView === 'orgs' ? (
                      scope.all_organizations && scope.organizations.length === 0 ? (
                        <span style={{ fontSize: 12, color: c.ink60 }}>All organizations on this website.</span>
                      ) : scope.organizations.length === 0 ? (
                        <span style={{ fontSize: 12, color: c.ink40 }}>No organizations.</span>
                      ) : (
                        <div className="flex flex-wrap gap-1">
                          {scope.organizations.map((o) => <Pill key={o.id} state="neutral">{o.name}</Pill>)}
                        </div>
                      )
                    ) : (
                      scope.all_tenders && scope.tenders.length === 0 ? (
                        <span style={{ fontSize: 12, color: c.ink60 }}>All tenders on this website.</span>
                      ) : scope.tenders.length === 0 ? (
                        <span style={{ fontSize: 12, color: c.ink40 }}>No tenders.</span>
                      ) : (
                        <div>
                          {scope.tenders.map((t) => (
                            <div key={t.id} className="py-1" style={{ borderBottom: `1px solid ${c.ruleSoft}`, fontSize: 12 }}>
                              <Mono style={{ fontSize: 10.5, color: c.ink40 }}>#{t.tender_id || t.id}</Mono>{' '}
                              <span style={{ color: c.ink }}>{t.title || '—'}</span>
                              <span style={{ color: c.ink40 }}> · {t.org_chain || '—'}{t.closing_date ? ` · closes ${t.closing_date}` : ''}</span>
                            </div>
                          ))}
                        </div>
                      )
                    )}
                  </td>
                </tr>
              )}
              </React.Fragment>
              ); })}</tbody>
            </table>
          </div>
        )}
        {suppressedSites.length > 0 && (
          <div style={{ borderTop: `1px solid ${c.rule}` }}>
            {suppressedSites.map((s) => (
              <div key={s.website_id} className="flex items-center justify-between gap-3 px-3 py-2" style={{ fontSize: 12, color: c.ink60 }}>
                <span>Bookmark auto-scrape is <b>off</b> for <span style={{ color: c.ink }}>{s.website_name}</span> (job was deleted).</span>
                <Btn size="sm" busy={busy === `resume-${s.website_id}`} onClick={() => resumeBookmarkSite(s)}>Resume</Btn>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card pad={false} style={{ marginBottom: 10 }}>
        <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-3" style={{ borderBottom: `1px solid ${c.rule}` }}>
          <div>
            <SubHead>Organizations</SubHead>
            <div style={{ fontSize: 12, color: c.ink60 }}>Select organizations to scrape.</div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <TextIn value={orgSearch} onChange={setOrgSearch} w={220} placeholder="Search organizations" />
            <Btn size="sm" variant="primary" icon={Play} busy={busy === 'scrape-selected'} disabled={currentSelectedOrgCount === 0} onClick={queueScrape}>Run</Btn>
          </div>
        </div>
        <div className="overflow-auto" style={{ maxHeight: 310 }}>
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead style={{ position: 'sticky', top: 0, zIndex: 1 }}><tr style={{ background: c.paper }}>
              <th className="px-3 py-2 text-left" style={{ width: 36, borderBottom: `1px solid ${c.rule}` }}><input type="checkbox" aria-label="Select all shown organizations" checked={shownOrgs.length > 0 && shownOrgs.every((org) => selectedOrgs.has(org.id))} onChange={(e) => setSelectedOrgs((current) => {
                const next = new Set(current);
                shownOrgs.forEach((org) => e.target.checked ? next.add(org.id) : next.delete(org.id));
                return next;
              })} style={{ accentColor: c.indigo }} /></th>
              <th className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>
                <span className="inline-flex items-center gap-3">
                  Organization
                  <label className="inline-flex items-center gap-1.5" style={{ cursor: 'pointer', textTransform: 'none', letterSpacing: 0, fontFamily: sans, fontSize: 11.5 }}
                    title="Hide organizations that are already part of another recurring scrape job">
                    <input type="checkbox" checked={hideExistingOrgs} onChange={(e) => setHideExistingOrgs(e.target.checked)} style={{ accentColor: c.indigo }} />
                    Hide Existing
                  </label>
                </span>
              </th>
              {['Tenders', 'Last scrape'].map((th) => <th key={th} className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>{th}</th>)}
            </tr></thead>
            <tbody>{shownOrgs.map((org) => { const existing = orgJobs.get(org.id); return <tr key={org.id} style={{ borderBottom: `1px solid ${c.ruleSoft}`, background: existing ? c.amberSoft : undefined }}>
              <td className="px-3 py-2"><input type="checkbox" checked={selectedOrgs.has(org.id)} onChange={() => toggle(setSelectedOrgs, org.id)} style={{ accentColor: c.indigo }} /></td>
              <td className="px-3 py-2" style={{ fontSize: 12.5, color: c.ink }}>
                {org.name}
                {existing && <span className="ml-2 align-middle" title={`Already in: ${existing.names.join(', ')}`}><Pill state="warn">{`In job: ${existing.names[0]}${existing.names.length > 1 ? ` +${existing.names.length - 1}` : ''}`}</Pill></span>}
              </td>
              <td className="px-3 py-2"><Mono style={{ fontSize: 11.5, color: c.ink60 }}>{org.tender_count ?? 0}</Mono></td>
              <td className="px-3 py-2"><Mono style={{ fontSize: 11.5, color: c.ink60 }}>{org.last_scraped_at ? fmtDateTime(org.last_scraped_at * 1000) : '—'}</Mono></td>
            </tr>; })}</tbody>
          </table>
          {!loading && shownOrgs.length === 0 && <Empty icon={Layers} title="No organizations match this search." />}
        </div>
      </Card>

      <Card pad={false}>
        <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-3" style={{ borderBottom: `1px solid ${c.rule}` }}>
          <div>
            <SubHead>Tenders</SubHead>
            <div style={{ fontSize: 12, color: c.ink60 }}>Download refreshes tender data first, then automatically chooses a full or update download.</div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <TextIn value={tenderSearch} onChange={setTenderSearch} w={210} placeholder="Search tenders" />
            <Btn size="sm" variant="primary" icon={Play} busy={busy === 'refresh-selected'} disabled={currentSelectedTenderCount === 0} onClick={queueTenderRefresh}>Run</Btn>
            <Btn size="sm" variant="success" icon={Download} busy={busy === 'download-selected'} disabled={currentSelectedTenderCount === 0} onClick={queueDownload}>Download</Btn>
          </div>
        </div>
        <div className="overflow-auto" style={{ maxHeight: 360 }}>
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead style={{ position: 'sticky', top: 0, zIndex: 1 }}><tr style={{ background: c.paper }}>
              <th className="px-3 py-2 text-left" style={{ width: 36, borderBottom: `1px solid ${c.rule}` }}><input type="checkbox" aria-label="Select shown tenders" checked={shownTenders.length > 0 && shownTenders.every((tender) => selectedTenders.has(tender.id))} onChange={(e) => setSelectedTenders((current) => { const next = new Set(current); shownTenders.forEach((tender) => e.target.checked ? next.add(tender.id) : next.delete(tender.id)); return next; })} style={{ accentColor: c.indigo }} /></th>
              <th className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>
                <span className="inline-flex items-center gap-3 whitespace-nowrap">
                  Tender ID
                  <label className="inline-flex items-center gap-1.5" style={{ cursor: 'pointer', textTransform: 'none', letterSpacing: 0, fontFamily: sans, fontSize: 11.5 }}
                    title="Hide tenders that are already part of another recurring job">
                    <input type="checkbox" checked={hideExistingTenders} onChange={(e) => setHideExistingTenders(e.target.checked)} style={{ accentColor: c.indigo }} />
                    Hide Existing
                  </label>
                </span>
              </th>
              {['Organization / title', 'Last scrape', 'Schedule', 'Download'].map((th) => <th key={th} className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>{th}</th>)}
            </tr></thead>
            <tbody>{shownTenders.map((tender) => { const existing = tenderJobs.get(tender.id); return <tr key={tender.id} style={{ borderBottom: `1px solid ${c.ruleSoft}`, background: existing ? c.amberSoft : undefined }}>
              <td className="px-3 py-2"><input type="checkbox" checked={selectedTenders.has(tender.id)} onChange={() => toggle(setSelectedTenders, tender.id)} style={{ accentColor: c.indigo }} /></td>
              <td className="px-3 py-2">
                <Mono style={{ fontSize: 11.5, color: c.ink }}>{tender.tender_id || '—'}</Mono>
                {existing && <div className="mt-1" title={`Already in: ${existing.names.join(', ')}`}><Pill state="warn">{`In job: ${existing.names[0]}${existing.names.length > 1 ? ` +${existing.names.length - 1}` : ''}`}</Pill></div>}
              </td>
              <td className="px-3 py-2" style={{ minWidth: 260 }}><div style={{ fontSize: 12, color: c.ink }}>{tender.org_chain || '—'}</div><div style={{ fontSize: 11.5, color: c.ink60, marginTop: 2 }}>{tender.title || '—'}</div></td>
              <td className="px-3 py-2"><Mono style={{ fontSize: 11, color: c.ink60 }}>{tender.last_scraped_at ? fmtDateTime(tender.last_scraped_at * 1000) : '—'}</Mono></td>
              <td className="px-3 py-2"><Pill state={tender.scrape_enabled ? 'info' : 'neutral'}>{tender.scrape_enabled ? `${tender.scrape_interval_minutes} min` : 'off'}</Pill></td>
              <td className="px-3 py-2"><Pill state={tender.download_status === 'complete' ? 'ok' : tender.download_status === 'failed' ? 'error' : 'neutral'}>{tender.download_status || 'not downloaded'}</Pill></td>
            </tr>; })}</tbody>
          </table>
          {!loading && shownTenders.length === 0 && <Empty icon={FileText} title="No tenders available. Scrape organizations first." />}
        </div>
      </Card>
    </Panel>
  );
}

function ArchivePanel({ toast, base, adminKey }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [websites, setWebsites] = useState([]);
  const [websiteId, setWebsiteId] = useState('');
  const [tenders, setTenders] = useState([]);
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState(null);
  // { [tenderDbId]: jobId } — tenders with a fetch-status job still queued/running.
  const [pendingJobs, setPendingJobs] = useState({});

  useEffect(() => {
    api.websites().then((rows) => {
      const next = Array.isArray(rows) ? rows : [];
      setWebsites(next);
      setWebsiteId((current) => current || String(next[0]?.id || ''));
    }).catch((err) => toast(err.message || 'Could not load websites'));
  }, [api, toast]);

  const loadData = useCallback(async () => {
    if (!websiteId) return;
    setLoading(true);
    try {
      const rows = await api.archivedTenders(websiteId, search);
      setTenders(Array.isArray(rows) ? rows : []);
    } catch (err) {
      toast(err.message || 'Could not load archived tenders');
    } finally {
      setLoading(false);
    }
  }, [api, toast, websiteId, search]);

  useEffect(() => { loadData(); }, [loadData]);

  // nProcure sites have no status/results scraper yet (the backend answers 409).
  const statusUnsupported = websites.find((w) => String(w.id) === String(websiteId))?.portal_type === 'nprocure';

  const fetchStatus = async (tender) => {
    setBusyId(tender.id);
    try {
      const job = await api.fetchTenderStatus(tender.id);
      const jobId = job.job_id || job.id;
      setPendingJobs((current) => ({ ...current, [tender.id]: jobId }));
      toast(`Fetch status job ${jobId || ''} queued for ${tender.tender_id || tender.id}`);
    } catch (err) {
      toast(err.message || 'Could not queue status fetch');
    }
    setBusyId(null);
  };

  // Poll the shared jobs queue for any tenders we're waiting on, and pull
  // a fresh tender list as soon as one finishes so status/Results show up
  // without the user having to click Refresh themselves.
  useEffect(() => {
    const pendingEntries = Object.entries(pendingJobs);
    if (pendingEntries.length === 0) return undefined;
    let cancelled = false;
    const t = setInterval(async () => {
      let jobs;
      try {
        jobs = await api.jobs();
      } catch {
        return;
      }
      if (cancelled) return;
      let anyResolved = false;
      setPendingJobs((current) => {
        const next = { ...current };
        for (const [tenderId, jobId] of Object.entries(current)) {
          const job = jobs.find((j) => String(j.id) === String(jobId));
          if (!job || job.status === 'done' || job.status === 'failed') {
            if (job?.status === 'failed') toast(job.error || `Fetch status failed for tender #${tenderId}`);
            delete next[tenderId];
            anyResolved = true;
          }
        }
        return next;
      });
      if (anyResolved) loadData();
    }, 3000);
    return () => { cancelled = true; clearInterval(t); };
  }, [pendingJobs, api, toast, loadData]);

  return (
    <Panel
      code="ARC" title="Archive" note="Archived tenders — check status and pull the result document"
      right={<Btn size="sm" icon={RefreshCw} busy={loading} disabled={!websiteId} onClick={loadData}>Refresh</Btn>}
    >
      <Card pad={false}>
        <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-3" style={{ borderBottom: `1px solid ${c.rule}` }}>
          <div>
            <SubHead>Archived tenders</SubHead>
            <div style={{ fontSize: 12, color: c.ink60 }}>Fetch Status checks the tender's current stage and, once a result is available, downloads it into a "Results" folder inside the tender's own folder.</div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Select value={websiteId} onChange={setWebsiteId} w={210} options={websites.map((website) => ({ value: String(website.id), label: website.name }))} />
            <TextIn value={search} onChange={setSearch} w={210} placeholder="Search tenders" />
          </div>
        </div>
        <div className="overflow-auto" style={{ maxHeight: 520 }}>
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead style={{ position: 'sticky', top: 0, zIndex: 1 }}><tr style={{ background: c.paper }}>
              {['Tender ID', 'Organization / title', 'Status', 'Last scrape', ''].map((th) => <th key={th} className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>{th}</th>)}
            </tr></thead>
            <tbody>{tenders.map((tender) => {
              const isPending = Object.prototype.hasOwnProperty.call(pendingJobs, tender.id);
              return (
              <tr key={tender.id} style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                <td className="px-3 py-2"><Mono style={{ fontSize: 11.5, color: c.ink }}>{tender.tender_id || '—'}</Mono></td>
                <td className="px-3 py-2" style={{ minWidth: 260 }}><div style={{ fontSize: 12, color: c.ink }}>{tender.org_chain || '—'}</div><div style={{ fontSize: 11.5, color: c.ink60, marginTop: 2 }}>{tender.title || '—'}</div></td>
                <td className="px-3 py-2">
                  {isPending
                    ? <Pill state="info"><Loader2 size={11} className="animate-spin" style={{ marginRight: 4, verticalAlign: -2 }} />Checking…</Pill>
                    : <Pill state={tender.status ? 'info' : 'neutral'}>{tender.status || 'Not Fetched'}</Pill>}
                </td>
                <td className="px-3 py-2"><Mono style={{ fontSize: 11, color: c.ink60 }}>{tender.last_scraped_at ? fmtDateTime(tender.last_scraped_at * 1000) : '—'}</Mono></td>
                <td className="px-3 py-2 text-right whitespace-nowrap" title={statusUnsupported ? 'Status checks are not supported for nProcure yet' : undefined}>
                  <Btn size="sm" variant="primary" icon={Search} busy={busyId === tender.id} disabled={!tender.tender_id || isPending || statusUnsupported} onClick={() => fetchStatus(tender)}>{isPending ? 'Checking…' : 'Fetch Status'}</Btn>
                </td>
              </tr>
              );
            })}</tbody>
          </table>
          {!loading && tenders.length === 0 && <Empty icon={Archive} title="No archived tenders for this website." />}
        </div>
      </Card>
    </Panel>
  );
}

function StoragePanel({ toast, env, base, adminKey, storageUrl, localScope }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [prefix, setPrefix] = useState('');
  const [data, setData] = useState(null);
  const [usage, setUsage] = useState(null);
  const isLocalFiles = env === 'local' && localScope === 'local';
  const backendStorageProvider = usage?.provider || '';
  const usingDrive = backendStorageProvider === 'google-drive' || String(storageUrl || '').startsWith('gdrive://');
  const storageLabel = usage?.label || (usingDrive ? 'Google Drive' : isLocalFiles ? 'Local folder' : 'Cloud storage');
  const [sel, setSel] = useState(new Set());
  const [q, setQ] = useState('');

  const reloadUsage = useCallback(() => {
    api.storageUsage().then(setUsage).catch((err) => toast(err.message || 'Could not load storage usage'));
  }, [api, toast]);
  const reloadListing = useCallback(() => {
    setData(null); setSel(new Set());
    api.storage(prefix).then(setData).catch((err) => toast(err.message || 'Could not list this folder'));
  }, [api, prefix, toast]);

  useEffect(() => { reloadUsage(); }, [reloadUsage]); // WIRE: GET /admin/storage/usage
  useEffect(() => { reloadListing(); }, [reloadListing]); // WIRE: GET /admin/storage?prefix=

  const crumbs = prefix ? prefix.replace(/\/$/, '').split('/') : [];
  const toggle = (name) => setSel((s) => { const n = new Set(s); n.has(name) ? n.delete(name) : n.add(name); return n; });

  const createFolder = async () => {
    const name = window.prompt('New folder name');
    if (!name) return;
    try {
      await api.storageAction('folder', { prefix, name }); // WIRE: POST /admin/storage/folder
      toast('Folder created');
      reloadListing();
    } catch (err) {
      toast(err.message || 'Could not create folder');
    }
  };

  const deleteSelected = async () => {
    if (!sel.size) return;
    try {
      await Promise.all(Array.from(sel).map((name) =>
        api.storageAction('delete', { path: `${prefix}${name}` }) // WIRE: DELETE /admin/storage
      ));
      toast(`${sel.size} items deleted`);
      setSel(new Set());
      reloadListing();
      reloadUsage();
    } catch (err) {
      toast(err.message || 'Delete failed');
    }
  };

  const getLinksForSelected = async () => {
    if (!sel.size) return;
    try {
      const results = await Promise.all(Array.from(sel).map((name) =>
        api.storageAction('signed-url', { path: `${prefix}${name}` }) // WIRE: POST /admin/storage/signed-url
      ));
      const urls = results.map((r) => r.url).filter(Boolean);
      if (urls.length) { try { await navigator.clipboard.writeText(urls.join('\n')); } catch {} }
      toast(`${sel.size} download links created`);
    } catch (err) {
      toast(err.message || 'Could not create links');
    }
  };

  const getLinkForFile = async (name) => {
    try {
      const r = await api.storageAction('signed-url', { path: `${prefix}${name}` }); // WIRE: POST /admin/storage/signed-url
      if (r.url) { try { await navigator.clipboard.writeText(r.url); } catch {} }
      toast('Download link copied');
    } catch (err) {
      toast(err.message || 'Could not create link');
    }
  };

  const filtered = useMemo(() => {
    if (!data) return null;
    const t = q.trim().toLowerCase();
    if (!t) return data;
    return { folders: data.folders.filter((f) => f.name.toLowerCase().includes(t)), files: data.files.filter((f) => f.name.toLowerCase().includes(t)) };
  }, [data, q]);

  return (
    <Panel
      code="FS" title="Files" note={`${storageLabel}${backendStorageProvider ? ` · ${backendStorageProvider}` : ''}`}
      right={
        <div className="flex items-center gap-2">
          <Btn size="sm" icon={Plus} onClick={createFolder}>New folder</Btn>
          <Btn size="sm" icon={Upload} onClick={() => toast('Upload started')}>Upload</Btn>
        </div>
      }
    >
      {isLocalFiles && (
        <div className="flex items-center gap-2 p-3 mb-4" style={{ background: c.amberSoft, border: `1px solid #E4CFA4` }}>
          <AlertTriangle size={14} style={{ color: c.amber }} />
          <span style={{ fontSize: 12.5, color: c.amber }}>
            Showing <Mono style={{ fontSize: 12 }}>{storageUrl}</Mono> on this machine — not the shared bucket. Switch back to "Server only" in Settings → Connection to browse the cloud bucket.
          </span>
        </div>
      )}
      {usage && (
        <Card style={{ marginBottom: 10 }}>
          <div className="grid gap-x-10 md:grid-cols-2">
            <div>
              <RegisterRow label="Provider" value={storageLabel} />
              <RegisterRow label="Storage" value={usage.root || storageUrl || 'Not configured'} />
              <RegisterRow label="Objects" value={usage.objects.toLocaleString('en-IN')} />
            </div>
            <div>
              <RegisterRow label="Stored" value={usage.quota ? `${fmtBytes(usage.used)} of ${fmtBytes(usage.quota)}` : fmtBytes(usage.used)} />
              <RegisterRow label="Deleted after" value={usage.lifecycleDays ? `${usage.lifecycleDays} days` : 'Not configured'} />
            </div>
          </div>
          {usage.quota ? <div className="mt-2"><Bar pct={(usage.used / usage.quota) * 100} h={5} /></div> : null}
        </Card>
      )}

      <Card pad={false}>
        <div className="flex flex-wrap items-center gap-2 p-3" style={{ borderBottom: `1px solid ${c.rule}`, background: c.paper }}>
          {prefix && (
            <button onClick={() => setPrefix(crumbs.slice(0, -1).join('/') + (crumbs.length > 1 ? '/' : ''))}
              className="flex items-center" style={{ color: c.ink60, cursor: 'pointer' }} aria-label="Up one level">
              <ArrowLeft size={14} />
            </button>
          )}
          <button onClick={() => setPrefix('')} style={{ fontFamily: mono, fontSize: 12, color: prefix ? c.indigo : c.ink, cursor: 'pointer' }}>{usingDrive ? 'drive' : 'storage'}</button>
          {crumbs.map((cb, i) => (
            <span key={i} className="flex items-center gap-2">
              <ChevronRight size={12} style={{ color: c.ink40 }} />
              <button onClick={() => setPrefix(crumbs.slice(0, i + 1).join('/') + '/')}
                style={{ fontFamily: mono, fontSize: 12, color: i === crumbs.length - 1 ? c.ink : c.indigo, cursor: 'pointer' }}>{cb}</button>
            </span>
          ))}
          <span className="flex-1" />
          <span className="flex items-center gap-1.5 px-2" style={{ border: `1px solid ${c.rule}`, background: c.card }}>
            <Search size={12} style={{ color: c.ink40 }} />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter"
              style={{ fontFamily: mono, fontSize: 12, padding: '4px 0', width: 120, border: 'none', outline: 'none', background: 'transparent', color: c.ink }} />
          </span>
        </div>

        {sel.size > 0 && (
          <div className="flex items-center gap-2 px-3 py-2" style={{ background: c.indigoSoft, borderBottom: `1px solid ${c.rule}` }}>
            <Mono style={{ fontSize: 11.5, color: c.indigo }}>{sel.size} selected</Mono>
            <span className="flex-1" />
            <Btn size="sm" icon={Download} onClick={getLinksForSelected}>Get links</Btn>
            <Btn size="sm" variant="danger" icon={Trash2} onClick={deleteSelected}>Delete</Btn>
          </div>
        )}

        {!filtered ? (
          <Empty icon={Loader2} title="Reading bucket…" />
        ) : filtered.folders.length + filtered.files.length === 0 ? (
          <Empty icon={Folder} title={q ? 'No names match that filter.' : 'This folder is empty. Upload a file to fill it.'} />
        ) : (
          <div>
            {filtered.folders.map((f) => (
              <div key={f.name} className="flex items-center gap-3 px-3 py-2" style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                <input type="checkbox" checked={sel.has(f.name)} onChange={() => toggle(f.name)} style={{ accentColor: c.indigo }} />
                <button onClick={() => setPrefix(prefix + f.name + '/')} className="flex items-center gap-2 min-w-0 flex-1 text-left" style={{ cursor: 'pointer' }}>
                  <Folder size={14} style={{ color: c.indigo, flexShrink: 0 }} />
                  <span className="truncate" style={{ fontFamily: mono, fontSize: 12.5, color: c.ink }}>{f.name}</span>
                </button>
                <Mono style={{ fontSize: 11.5, color: c.ink40 }}>{f.items != null ? `${f.items} items` : '—'}</Mono>
                <Mono style={{ fontSize: 11.5, color: c.ink60, width: 68, textAlign: 'right' }}>{fmtBytes(f.size)}</Mono>
              </div>
            ))}
            {filtered.files.map((f) => (
              <div key={f.name} className="flex items-center gap-3 px-3 py-2" style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                <input type="checkbox" checked={sel.has(f.name)} onChange={() => toggle(f.name)} style={{ accentColor: c.indigo }} />
                <FileText size={14} style={{ color: c.ink40, flexShrink: 0 }} />
                <span className="truncate flex-1" style={{ fontFamily: mono, fontSize: 12.5, color: c.ink }}>{f.name}</span>
                <Mono className="hidden sm:inline" style={{ fontSize: 11.5, color: c.ink40 }}>
                  {fmtDateTime(f.modified, { seconds: false })}
                </Mono>
                <Mono style={{ fontSize: 11.5, color: c.ink60, width: 68, textAlign: 'right' }}>{fmtBytes(f.size)}</Mono>
                <button onClick={() => getLinkForFile(f.name)} style={{ color: c.ink40, cursor: 'pointer' }} aria-label={`Copy link for ${f.name}`}>
                  <ExternalLink size={13} />
                </button>
              </div>
            ))}
          </div>
        )}
      </Card>
    </Panel>
  );
}

let _logLineSeq = 0;
// Module-level ring buffer so the last lines survive LogsPanel unmounting on a
// tab change (it holds `lines` in local state and is fully torn down when the
// tab isn't 'logs'). Deduped by the server's stable per-line `seq`.
const _LOG_RING_MAX = 500;
let _logRing = [];
let _logRingLastSeq = 0;

// Real log lines are plain strings — level/source aren't tagged upstream, so
// they're guessed from the message text (best-effort, not fabricated data).
function _classifyLogLine(raw) {
  // raw is either a plain string (older server) or { text, ts, seq } where ts
  // is epoch seconds when the line was emitted and seq is a monotonic id.
  const isObj = raw && typeof raw === 'object';
  const text = String(isObj ? (raw.text ?? '') : raw);
  const tsSec = isObj ? raw.ts : null;
  const ts = Number.isFinite(tsSec) ? new Date(tsSec * 1000) : new Date();
  const seq = isObj && Number.isFinite(raw.seq) ? raw.seq : null;
  const lower = text.toLowerCase();
  const level = /error|exception|traceback/.test(lower) ? 'error' : /warn/.test(lower) ? 'warn' : 'info';
  let source = 'api';
  if (/captcha|session|portal|scraper|selenium|chrome/.test(lower)) source = 'scraper';
  else if (/upload|download|gcs|drive|storage|bucket/.test(lower)) source = 'storage';
  else if (/\bjob\b|queued|claimed|worker/.test(lower)) source = 'worker';
  else if (/\bsql\b|postgres|sqlite|upsert|database|\btable\b/.test(lower)) source = 'db';
  return { id: ++_logLineSeq, seq, ts, level, source, message: text };
}

// Classify + append to the shared ring, skipping any line we've already seen
// (server `seq`). Returns the line when it was added, else null.
function _pushLogLine(raw) {
  const line = _classifyLogLine(raw);
  if (line.seq != null) {
    // A far-lower seq than we've seen means the backend restarted and its
    // sequence reset — accept the new run instead of filtering it out forever.
    if (line.seq < _logRingLastSeq - 100) _logRingLastSeq = 0;
    if (line.seq <= _logRingLastSeq) return null;
    _logRingLastSeq = line.seq;
  }
  _logRing.push(line);
  if (_logRing.length > _LOG_RING_MAX) _logRing = _logRing.slice(-_LOG_RING_MAX);
  return line;
}

function LogsPanel({ base, adminKey }) {
  const savedFilters = useMemo(loadLogFilters, []);
  // Seed from the shared ring so a return to this tab shows the last lines
  // immediately instead of an empty panel.
  const [lines, setLines] = useState(() => _logRing.slice());
  const [levels, setLevels] = useState(() => new Set(savedFilters.levels));
  const [source, setSource] = useState(savedFilters.source);
  const [q, setQ] = useState(savedFilters.q);
  const [follow, setFollow] = useState(true);
  const boxRef = useRef(null);

  useEffect(() => {
    try {
      localStorage.setItem(LOG_FILTERS_KEY, JSON.stringify({ levels: [...levels], source, q }));
    } catch {}
  }, [levels, source, q]);

  // WIRE: EventSource(`${base}/admin/logs/stream`), falling back to polling
  // GET /admin/logs/live if the stream can't be opened.
  useEffect(() => {
    if (!follow || !base) return undefined;
    let stopped = false;
    let es = null;
    let pollTimer = null;
    let sinceSeq = 0;

    // Push through the shared ring (dedups by server seq) and re-render from it.
    const appendLine = (raw) => { if (_pushLogLine(raw)) setLines(() => _logRing.slice()); };

    // Backfill anything that streamed while this tab was elsewhere (server keeps
    // the last few hundred lines); dedup by seq keeps it from doubling.
    (async () => {
      try {
        const payload = await apiFetch(base, `/admin/logs/live?since_seq=0`, { adminKey });
        (payload.entries || payload.lines || []).forEach(appendLine);
      } catch {}
    })();

    const startPolling = () => {
      if (pollTimer || stopped) return;
      const tick = async () => {
        try {
          const payload = await apiFetch(base, `/admin/logs/live?since_seq=${sinceSeq}`, { adminKey });
          sinceSeq = payload.next_seq ?? sinceSeq;
          (payload.entries || payload.lines || []).forEach(appendLine);
        } catch {}
      };
      tick();
      pollTimer = setInterval(tick, 2000);
    };

    try {
      const url = `${base.replace(/\/+$/, '')}/admin/logs/stream${adminKey ? `?admin_key=${encodeURIComponent(adminKey)}` : ''}`;
      es = new EventSource(url);
      es.onmessage = (evt) => {
        try {
          const payload = JSON.parse(evt.data);
          if (payload && payload.line != null) {
            appendLine((payload.ts != null || payload.seq != null)
              ? { text: payload.line, ts: payload.ts, seq: payload.seq }
              : payload.line);
          }
        } catch {}
      };
      es.onerror = () => {
        if (es) { es.close(); es = null; }
        if (!stopped) startPolling();
      };
    } catch {
      startPolling();
    }

    return () => {
      stopped = true;
      if (es) es.close();
      if (pollTimer) clearInterval(pollTimer);
    };
  }, [follow, base, adminKey]);

  const shown = useMemo(() => lines.filter((l) =>
    levels.has(l.level) &&
    (source === 'all' || l.source === source) &&
    (!q.trim() || l.message.toLowerCase().includes(q.trim().toLowerCase()))
  ), [lines, levels, source, q]);

  useEffect(() => { if (follow && boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight; }, [shown, follow]);

  const lvlColor = { debug: '#6E8496', info: '#7FB6E0', warn: '#E0B057', error: '#E27A6C' };
  const toggleLevel = (l) => setLevels((s) => { const n = new Set(s); n.has(l) ? n.delete(l) : n.add(l); return n; });

  return (
    <Panel
      code="LOG" title="Logs" note="Live from the running service"
      right={
        <div className="flex items-center gap-2">
          <Btn size="sm" icon={follow ? Pause : Play} onClick={() => setFollow(!follow)}>{follow ? 'Pause' : 'Follow'}</Btn>
          <Btn size="sm" icon={Download}>Export</Btn>
        </div>
      }
    >
      <div className="flex flex-wrap items-center gap-2 mb-3">
        {LOG_LEVELS.map((l) => (
          <button key={l} onClick={() => toggleLevel(l)}
            style={{
              fontFamily: mono, fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', padding: '4px 10px',
              background: levels.has(l) ? c.ink : c.card, color: levels.has(l) ? '#fff' : c.ink40,
              border: `1px solid ${levels.has(l) ? c.ink : c.rule}`, cursor: 'pointer',
            }}>{l}</button>
        ))}
        <Select value={source} onChange={setSource} w={130} options={[{ value: 'all', label: 'all sources' }, ...LOG_SOURCES]} />
        <span className="flex items-center gap-1.5 px-2" style={{ border: `1px solid ${c.rule}`, background: c.card }}>
          <Filter size={12} style={{ color: c.ink40 }} />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search text"
            style={{ fontFamily: mono, fontSize: 12, padding: '5px 0', width: 150, border: 'none', outline: 'none', background: 'transparent', color: c.ink }} />
        </span>
        <span className="flex-1" />
        <Mono style={{ fontSize: 11.5, color: c.ink60 }}>{shown.length} of {lines.length} lines</Mono>
      </div>

      {/* The one inverted surface in the app: machine output on a machine ground */}
      <div ref={boxRef} className="overflow-auto bm-console"
        style={{ background: c.console, border: `1px solid ${c.consoleRule}`, height: 460, padding: '10px 0' }}>
        {shown.length === 0 ? (
          <div className="flex items-center justify-center h-full">
            <span style={{ fontFamily: mono, fontSize: 12.5, color: '#5C6E7C' }}>Nothing matches these filters. Widen the level or clear the search.</span>
          </div>
        ) : shown.map((l) => (
          <div key={l.id} className="flex gap-3 px-3 py-0.5 bm-line" style={{ fontFamily: mono, fontSize: 12, lineHeight: 1.65 }}>
            <span style={{ color: '#556777', flexShrink: 0 }}>{fmtTime(l.ts)}</span>
            <span style={{ color: lvlColor[l.level], flexShrink: 0, width: 42, textTransform: 'uppercase', fontSize: 10.5, paddingTop: 2 }}>{l.level}</span>
            <span style={{ color: '#7C8FA0', flexShrink: 0, width: 58 }}>{l.source}</span>
            <span style={{ color: l.level === 'error' ? '#F0A79B' : c.consoleInk, wordBreak: 'break-word' }}>{l.message}</span>
          </div>
        ))}
      </div>
    </Panel>
  );
}

function CaptchaPanel({ toast, captchas, setCaptchas, base, adminKey }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [answer, setAnswer] = useState('');
  const [busy, setBusy] = useState(null);
  const [stats, setStats] = useState(null);
  const [now, setNow] = useState(Date.now());
  const inputRef = useRef(null);

  useEffect(() => { api.captchaStats().then(setStats).catch(() => {}); }, [api]); // WIRE: GET /admin/captchas/stats
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);

  const active = captchas[0];

  // Drop challenges the scraper has already given up waiting on
  useEffect(() => {
    setCaptchas((q) => {
      const live = q.filter((x) => x.expiresAt > Date.now());
      return live.length === q.length ? q : live;
    });
  }, [now, setCaptchas]);

  useEffect(() => { setAnswer(''); inputRef.current?.focus(); }, [active?.id]);

  const send = async () => {
    if (!active || !answer.trim()) return;
    setBusy('send');
    try {
      await api.answerCaptcha(active.id, answer.trim()); // WIRE: POST /admin/captchas/{id}/answer
      setCaptchas((q) => q.filter((x) => x.id !== active.id));
      setAnswer('');
      toast(`Answer sent — ${active.jobId} resumed`);
    } catch (err) {
      toast(err.message || 'Could not send answer');
    }
    setBusy(null);
  };

  const refresh = async () => {
    if (!active) return;
    setBusy('refresh');
    try {
      const r = await api.refreshCaptcha(active.id); // WIRE: POST /admin/captchas/{id}/refresh
      setCaptchas((q) => q.map((x) => (x.id === active.id ? { ...x, image: r.image } : x)));
      setAnswer(''); inputRef.current?.focus();
    } catch (err) {
      toast(err.message || 'Could not refresh captcha');
    }
    setBusy(null);
  };

  const skip = async (action) => {
    if (!active) return;
    setBusy(action);
    try {
      await api.skipCaptcha(active.id, action); // WIRE: POST /admin/captchas/{id}/skip
      setCaptchas((q) => q.filter((x) => x.id !== active.id));
      toast(action === 'requeue' ? `${active.jobId} sent back to the queue` : `${active.jobId} abandoned`);
    } catch (err) {
      toast(err.message || 'Action failed');
    }
    setBusy(null);
  };

  const secsLeft = active ? Math.max(0, Math.round((active.expiresAt - now) / 1000)) : 0;
  const totalTtl = active ? Math.round((active.expiresAt - active.receivedAt) / 1000) : 1;
  const urgency = secsLeft < 30 ? c.stamp : secsLeft < 75 ? c.amber : c.seal;

  return (
    <Panel
      code="CAP" title="Captchas" note="Reads the model could not finish"
      right={
        <div className="flex items-center gap-2">
          <Pill state={captchas.length ? 'error' : 'ok'}>{captchas.length} waiting</Pill>
          <Btn size="sm" icon={RefreshCw} onClick={() => api.captchaQueue().then(setCaptchas).catch((err) => toast(err.message || 'Could not refresh'))}>Refresh</Btn>
        </div>
      }
    >
      {stats && (
        <StatStrip
          items={[
            ['Solved by model', stats.autoSolved, c.seal],
            ['Sent to you', stats.handedOver, c.indigo],
            ['You answered', stats.solvedByYou, c.ink],
            ['Ran out of time', stats.timedOut, stats.timedOut ? c.stamp : c.ink60],
          ]}
          note="last 24 hours"
        />
      )}

      {!active ? (
        <Card>
          <Empty icon={ShieldCheck} title="Nothing waiting. The model is clearing these on its own." />
          {stats && (
            <div className="pt-3 mx-auto" style={{ maxWidth: 380, borderTop: `1px solid ${c.ruleSoft}` }}>
              <RegisterRow label="Solved without you" value={`${stats.autoRate}%`} tone={c.seal} />
              <RegisterRow label="Your average reply" value={`${stats.avgResponseS}s`} />
            </div>
          )}
        </Card>
      ) : (
        <div className="grid gap-3 lg:grid-cols-5">
          {/* Active challenge */}
          <div className="lg:col-span-3">
            <Card>
              <div className="flex items-center justify-between gap-3 mb-3">
                <div className="flex items-center gap-2">
                  <Timer size={14} style={{ color: urgency }} />
                  <span style={{ fontFamily: cond, fontWeight: 700, fontSize: 17, color: c.ink }}>
                    {secsLeft}s left
                  </span>
                  <span style={{ fontSize: 12.5, color: c.ink60 }}>before the session gives up</span>
                </div>
                <Mono style={{ fontSize: 11.5, color: c.ink40 }}>{active.id}</Mono>
              </div>
              <Bar pct={(secsLeft / totalTtl) * 100} tone={urgency} h={5} />

              <div className="flex justify-center py-5">
                <img
                  src={active.image} alt="Captcha from the tender portal"
                  style={{ border: `1px solid ${c.rule}`, imageRendering: 'auto', width: 240, height: 84, background: '#fff' }}
                />
              </div>

              <div className="flex flex-wrap items-center justify-center gap-2 mb-4">
                <input
                  ref={inputRef} value={answer} autoFocus
                  onChange={(e) => setAnswer(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') send(); }}
                  placeholder="Type what you see"
                  aria-label="Captcha answer"
                  style={{
                    fontFamily: mono, fontSize: 20, letterSpacing: '0.22em', textAlign: 'center',
                    height: 51, padding: '0 12px', width: 240, border: `1px solid ${c.ink}`, background: c.card,
                    color: c.ink, outline: 'none', boxSizing: 'border-box',
                  }}
                />
                <Btn variant="primary" icon={Send} busy={busy === 'send'} disabled={!answer.trim()} onClick={send} style={{ height: 51, padding: '0 14px' }}>Send answer</Btn>
                <Btn icon={RefreshCw} busy={busy === 'refresh'} onClick={refresh} style={{ height: 51, padding: '0 14px' }}>New image</Btn>
              </div>

              <div className="flex items-center justify-center gap-2 pt-3" style={{ borderTop: `1px solid ${c.ruleSoft}` }}>
                <span style={{ fontSize: 11.5, color: c.ink40 }}>Press Enter to send · the next one loads straight after</span>
              </div>
            </Card>

            <Card style={{ marginTop: 14 }}>
              <SubHead>Why this reached you</SubHead>
              <div className="flex items-start gap-2 p-2.5 mb-2" style={{ background: c.amberSoft, border: `1px solid #E4CFA4` }}>
                <AlertTriangle size={13} style={{ color: c.amber, marginTop: 2, flexShrink: 0 }} />
                <span style={{ fontSize: 12.5, color: c.amber }}>{active.reason}</span>
              </div>
              <div className="grid gap-x-10 md:grid-cols-2">
                <div>
                  <RegisterRow label="Tender" value={active.tenderId} />
                  <RegisterRow label="Portal" value={active.portal} />
                </div>
                <div>
                  <RegisterRow label="Job" value={active.jobId} />
                  <RegisterRow label="Model tried" value={`${active.aiAttempts}× · read “${active.aiGuess}” at ${(active.aiConfidence * 100).toFixed(0)}%`}
                    tone={active.aiConfidence < 0.5 ? c.stamp : c.ink} />
                </div>
              </div>
            </Card>
          </div>

          {/* Waiting behind it */}
          <div className="lg:col-span-2">
            <Card pad={false}>
              <div className="px-4 pt-4 pb-2"><SubHead>Waiting behind this</SubHead></div>
              {captchas.length === 1 ? (
                <div className="px-4 pb-5">
                  <span style={{ fontSize: 12.5, color: c.ink60 }}>Nothing else queued.</span>
                </div>
              ) : captchas.slice(1).map((x) => {
                const left = Math.max(0, Math.round((x.expiresAt - now) / 1000));
                return (
                  <div key={x.id} className="flex items-center gap-3 px-4 py-3" style={{ borderTop: `1px solid ${c.ruleSoft}` }}>
                    <img src={x.image} alt="" style={{ width: 76, height: 27, border: `1px solid ${c.rule}`, objectFit: 'cover' }} />
                    <div className="min-w-0 flex-1">
                      <Mono style={{ fontSize: 12, color: c.ink, display: 'block' }} className="truncate">{x.tenderId}</Mono>
                      <span style={{ fontSize: 11, color: c.ink40 }}>{x.portal} · {x.jobId}</span>
                    </div>
                    <Mono style={{ fontSize: 11.5, color: left < 30 ? c.stamp : c.ink60 }}>{left}s</Mono>
                  </div>
                );
              })}
              <div className="p-4 flex flex-wrap gap-2" style={{ borderTop: `1px solid ${c.rule}`, background: c.paper }}>
                <Btn size="sm" icon={SkipForward} busy={busy === 'requeue'} onClick={() => skip('requeue')}>Skip for now</Btn>
                <Btn size="sm" variant="danger" icon={X} busy={busy === 'abandon'} onClick={() => skip('abandon')}>Abandon job</Btn>
              </div>
            </Card>
          </div>
        </div>
      )}
    </Panel>
  );
}

// Expanded detail for one user row: their cloud-synced blob (bookmarks,
// projects, templates, checklist, column prefs — from client_user_sync),
// recent client activity, the raw JSON, and a reset action.
// Sections a client account can be allowed (server/org_access.py SECTIONS).
const SECTION_OPTIONS = [
  { key: 'active', label: 'Active tenders', defaultOn: true },
  { key: 'archived', label: 'Archived', defaultOn: true },
  { key: 'bookmarks', label: 'Bookmarks', defaultOn: true },
  { key: 'projects', label: 'Projects', defaultOn: true },
  { key: 'portal_search', label: 'Portal search', defaultOn: false,
    hint: "Search a tender ID on a NIC portal from the user's app. Off by default." },
];

function SectionToggles({ value, onChange, disabled, busyKey }) {
  const perms = value || {};
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
      {SECTION_OPTIONS.map(({ key, label, defaultOn, hint }) => (
        <span key={key} title={hint} className="inline-flex items-center gap-1.5" style={{ fontSize: 12, color: c.ink60 }}>
          <Toggle checked={key in perms ? perms[key] !== false : defaultOn} disabled={disabled || busyKey === key} onChange={(v) => onChange(key, v)} />
          {label}
        </span>
      ))}
      <span style={{ fontSize: 11.5, color: c.ink40 }}>Captcha · always on</span>
    </div>
  );
}

// Inline two-choice confirm for de-linking / dissolving: keep the org's
// bookmarks in the account(s), or wipe their data completely.
function KeepWipeConfirm({ message, busy, onChoose, onCancel }) {
  return (
    <div className="flex flex-wrap items-center gap-2 p-2 mt-2" style={{ background: c.amberSoft, border: '1px solid #E4CFA4' }}>
      <AlertTriangle size={13} style={{ color: c.amber }} />
      <span style={{ fontSize: 12, color: c.amber }}>{message}</span>
      <Btn size="sm" busy={busy} onClick={() => onChoose(true)}>Keep bookmarks</Btn>
      <Btn size="sm" variant="danger" busy={busy} onClick={() => onChoose(false)}>Wipe everything</Btn>
      <Btn size="sm" variant="ghost" onClick={onCancel}>Cancel</Btn>
    </div>
  );
}

function OrgsCard({ api, toast, users, orgs, refreshTick, onChanged }) {
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState('');
  const [newAdminId, setNewAdminId] = useState('');
  const [expandedId, setExpandedId] = useState(null);
  const [detail, setDetail] = useState(null); // detail of the expanded org, or { error }
  const [busy, setBusy] = useState('');
  const [renameDraft, setRenameDraft] = useState('');
  const [confirm, setConfirm] = useState(null); // { kind: 'dissolve' } | { kind: 'delink', userId, email }
  const [addUserId, setAddUserId] = useState('');
  const [addRole, setAddRole] = useState('member');

  const individuals = (users || []).filter((u) => u.account_type !== 'organisation');
  const userOptions = [{ value: '', label: 'Choose a user…' }, ...individuals.map((u) => ({ value: String(u.id), label: u.display_name ? `${u.email} (${u.display_name})` : u.email }))];
  const fmt = (ts) => (ts ? fmtDateTime(ts * 1000) : '—');
  const head = { fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 };

  const loadDetail = useCallback(async (id, quiet = false) => {
    if (!quiet) setDetail(null);
    try {
      const d = await api.org(id);
      setDetail(d);
      if (!quiet) setRenameDraft(d.name || '');
    } catch (err) {
      setDetail({ error: err.message || 'Could not load organisation' });
    }
  }, [api]);

  // The Users tab reloads every 15 s; keep an open org's requests/members current.
  useEffect(() => {
    if (expandedId != null && refreshTick > 0) loadDetail(expandedId, true);
  }, [refreshTick]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggleOrg = (id) => {
    setConfirm(null);
    setAddUserId('');
    if (expandedId === id) { setExpandedId(null); setDetail(null); return; }
    setExpandedId(id);
    loadDetail(id);
  };

  const run = async (key, fn, message) => {
    setBusy(key);
    try {
      await fn();
      if (message) toast(message);
      setConfirm(null);
      await onChanged();
      if (expandedId != null && key !== 'dissolve') await loadDetail(expandedId, true);
    } catch (err) {
      toast(err.message || 'Action failed');
    } finally {
      setBusy('');
    }
  };

  const createOrg = async () => {
    const name = newName.trim();
    if (!name || !newAdminId) return toast('Enter a name and choose the admin');
    const admin = individuals.find((u) => String(u.id) === String(newAdminId));
    if (!window.confirm(`Create "${name}" with ${admin?.email || 'this user'} as admin?\n\nTheir bookmarks and projects become the organisation's shared data.`)) return;
    setBusy('create');
    try {
      const created = await api.createOrg(name, newAdminId);
      toast(`Organisation "${name}" created`);
      setCreating(false); setNewName(''); setNewAdminId('');
      await onChanged();
      if (created?.id) { setExpandedId(created.id); setDetail(created); setRenameDraft(created.name || ''); }
    } catch (err) {
      toast(err.message || 'Could not create organisation');
    } finally {
      setBusy('');
    }
  };

  const copy = async (text) => { try { await navigator.clipboard.writeText(text); toast('Join code copied'); } catch {} };

  const renderDetail = (org) => {
    if (detail == null) return <div className="px-3 py-4"><Empty icon={Loader2} title="Loading organisation…" /></div>;
    if (detail.error) return <div className="px-3 py-3" style={{ fontSize: 12.5, color: c.stamp }}>{detail.error}</div>;
    const d = detail;
    const members = d.members || [];
    const requests = d.pending_requests || [];
    return (
      <div className="px-3 py-3" style={{ background: c.paper, borderTop: `1px solid ${c.rule}` }}>
        <div className="flex flex-wrap items-center gap-2">
          <TextIn value={renameDraft} onChange={setRenameDraft} w={220} placeholder="Organisation name" />
          <Btn size="sm" busy={busy === 'rename'} disabled={!renameDraft.trim() || renameDraft.trim() === d.name}
            onClick={() => run('rename', () => api.renameOrg(d.id, renameDraft.trim()), 'Organisation renamed')}>Rename</Btn>
          <span className="inline-flex items-center gap-1.5 ml-2" style={{ fontSize: 12, color: c.ink60 }}>
            Join code <Mono style={{ fontSize: 12.5, color: c.ink }}>{d.join_code}</Mono>
            <button onClick={() => copy(d.join_code)} style={{ color: c.ink40, cursor: 'pointer' }} aria-label="Copy join code"><Copy size={12} /></button>
          </span>
          <Btn size="sm" icon={RotateCcw} busy={busy === 'code'}
            onClick={() => { if (window.confirm('Issue a new join code? The current code stops working immediately.')) run('code', () => api.regenerateJoinCode(d.id), 'New join code issued'); }}>New code</Btn>
          <span className="flex-1" />
          <Btn size="sm" variant="danger" icon={Trash2} onClick={() => setConfirm({ kind: 'dissolve' })}>Dissolve</Btn>
        </div>
        {confirm?.kind === 'dissolve' && (
          <KeepWipeConfirm
            message={`Dissolve "${d.name}"? Every member becomes an individual and the shared projects are deleted.`}
            busy={busy === 'dissolve'}
            onCancel={() => setConfirm(null)}
            onChoose={(retain) => run('dissolve', async () => {
              await api.dissolveOrg(d.id, retain);
              setExpandedId(null); setDetail(null);
            }, retain ? 'Organisation dissolved (bookmarks kept)' : 'Organisation dissolved (data wiped)')}
          />
        )}

        <div className="mt-3" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60 }}>
          Join requests ({requests.length})
        </div>
        {requests.length === 0 ? (
          <div style={{ fontSize: 12, color: c.ink40, marginTop: 4 }}>No pending requests.</div>
        ) : (
          <Card pad={false} style={{ marginTop: 6 }}>
            {requests.map((r) => (
              <div key={r.id} className="flex flex-wrap items-center gap-3 px-3 py-2" style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                <span style={{ fontSize: 12.5, color: c.ink }}>{r.email}</span>
                {r.display_name && <span style={{ fontSize: 12, color: c.ink60 }}>{r.display_name}</span>}
                {r.note && <span style={{ fontSize: 12, color: c.ink60, fontStyle: 'italic' }}>“{r.note}”</span>}
                <Mono style={{ fontSize: 11, color: c.ink40 }}>{fmt(r.created_at)}</Mono>
                <span className="flex-1" />
                <Btn size="sm" variant="primary" icon={Check} busy={busy === `approve-${r.id}`}
                  onClick={() => run(`approve-${r.id}`, () => api.approveJoinRequest(d.id, r.id), `${r.email} approved`)}>Approve</Btn>
                <Btn size="sm" variant="ghost" icon={X} busy={busy === `reject-${r.id}`}
                  onClick={() => run(`reject-${r.id}`, () => api.rejectJoinRequest(d.id, r.id), `${r.email} rejected`)}>Reject</Btn>
              </div>
            ))}
          </Card>
        )}

        <div className="mt-3" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60 }}>
          Members ({members.length})
        </div>
        <Card pad={false} style={{ marginTop: 6 }}>
          <div className="overflow-x-auto">
            <table className="w-full" style={{ borderCollapse: 'collapse' }}>
              <thead><tr style={{ background: c.card }}>
                {['Member', 'Role', 'Sections', 'Last seen', ''].map((th) => <th key={th} className="text-left px-3 py-2" style={head}>{th}</th>)}
              </tr></thead>
              <tbody>
                {members.map((m) => (
                  <React.Fragment key={m.user_id}>
                    <tr style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                      <td className="px-3 py-2">
                        <div style={{ fontSize: 12.5, color: c.ink }}>{m.email}</div>
                        {m.display_name && <div style={{ fontSize: 11.5, color: c.ink60 }}>{m.display_name}</div>}
                        {m.status !== 'active' && <Pill state="error">{m.status}</Pill>}
                      </td>
                      <td className="px-3 py-2">
                        <Select value={m.role} w={110} disabled={busy === `role-${m.user_id}`}
                          onChange={(role) => run(`role-${m.user_id}`, () => api.setMemberRole(d.id, m.user_id, role), `${m.email} is now ${role}`)}
                          options={[{ value: 'admin', label: 'Admin' }, { value: 'member', label: 'Member' }]} />
                      </td>
                      <td className="px-3 py-2">
                        {m.role === 'admin' ? (
                          <span style={{ fontSize: 12, color: c.ink40 }}>Admins always have every section</span>
                        ) : (
                          <SectionToggles value={m.permissions}
                            busyKey={busy.startsWith(`perm-${m.user_id}-`) ? busy.slice(`perm-${m.user_id}-`.length) : null}
                            onChange={(key, v) => run(`perm-${m.user_id}-${key}`, () => api.setUserPermissions(m.user_id, { [key]: v }), null)} />
                        )}
                      </td>
                      <td className="px-3 py-2"><Mono style={{ fontSize: 11, color: c.ink60 }}>{fmt(m.last_seen_at)}</Mono></td>
                      <td className="px-3 py-2 text-right">
                        <Btn size="sm" variant="ghost" icon={Ban} onClick={() => setConfirm({ kind: 'delink', userId: m.user_id, email: m.email })}>Remove</Btn>
                      </td>
                    </tr>
                    {confirm?.kind === 'delink' && confirm.userId === m.user_id && (
                      <tr><td colSpan={5} className="px-3 pb-2">
                        <KeepWipeConfirm
                          message={`Remove ${m.email}? They become an individual and are signed out. Projects stay with the organisation.`}
                          busy={busy === `delink-${m.user_id}`}
                          onCancel={() => setConfirm(null)}
                          onChoose={(retain) => run(`delink-${m.user_id}`, () => api.delinkMember(d.id, m.user_id, retain),
                            `${m.email} removed${retain ? ' (bookmarks kept)' : ' (data wiped)'}`)}
                        />
                      </td></tr>
                    )}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </Card>

        <div className="flex flex-wrap items-center gap-2 mt-3">
          <span style={{ fontSize: 12, color: c.ink60 }}>Add member</span>
          <Select value={addUserId} onChange={setAddUserId} w={280} options={userOptions} />
          <Select value={addRole} onChange={setAddRole} w={110} options={[{ value: 'member', label: 'Member' }, { value: 'admin', label: 'Admin' }]} />
          <Btn size="sm" icon={Plus} busy={busy === 'add'} disabled={!addUserId}
            onClick={() => {
              const u = individuals.find((x) => String(x.id) === String(addUserId));
              if (!window.confirm(`Add ${u?.email || 'this user'} to "${d.name}"?\n\nTheir own bookmarks and projects are discarded and their devices are signed out.`)) return;
              run('add', async () => { await api.addOrgMember(d.id, addUserId, addRole); setAddUserId(''); }, `${u?.email || 'User'} added`);
            }}>Add</Btn>
        </div>
      </div>
    );
  };

  return (
    <Card pad={false} style={{ marginBottom: 10 }}>
      <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-3" style={{ borderBottom: `1px solid ${c.rule}` }}>
        <div>
          <SubHead>Organisations</SubHead>
          <div style={{ fontSize: 12, color: c.ink60 }}>Members share the organisation's bookmarks and projects. Sections control what each member's app shows.</div>
        </div>
        <Btn size="sm" icon={creating ? X : Plus} onClick={() => setCreating((v) => !v)}>{creating ? 'Close' : 'New organisation'}</Btn>
      </div>
      {creating && (
        <div className="flex flex-wrap items-center gap-2 px-3 py-3" style={{ borderBottom: `1px solid ${c.rule}`, background: c.paper }}>
          <TextIn value={newName} onChange={setNewName} w={220} placeholder="Organisation name" />
          <Select value={newAdminId} onChange={setNewAdminId} w={280} options={userOptions} />
          <Btn size="sm" variant="primary" busy={busy === 'create'} disabled={!newName.trim() || !newAdminId} onClick={createOrg}>Create</Btn>
          <span style={{ fontSize: 11.5, color: c.ink40 }}>The chosen individual becomes the admin.</span>
        </div>
      )}
      {orgs == null ? (
        <div className="px-3 py-3" style={{ fontSize: 12.5, color: c.ink40 }}>Organisations aren't available on this server.</div>
      ) : orgs.length === 0 ? (
        <Empty icon={Users} title="No organisations yet." />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead><tr style={{ background: c.paper }}>
              {['Organisation', 'Join code', 'Members', 'Requests', 'Created'].map((th) => <th key={th} className="text-left px-3 py-2" style={head}>{th}</th>)}
            </tr></thead>
            <tbody>
              {orgs.map((o) => (
                <React.Fragment key={o.id}>
                  <tr style={{ borderBottom: `1px solid ${expandedId === o.id ? 'transparent' : c.ruleSoft}` }}>
                    <td className="px-3 py-2" style={{ fontSize: 12.5, color: c.ink }}>
                      <button onClick={() => toggleOrg(o.id)} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: 'none', border: 'none', padding: 0, cursor: 'pointer', color: c.ink }}>
                        {expandedId === o.id ? <ChevronDown size={13} style={{ color: c.ink40 }} /> : <ChevronRight size={13} style={{ color: c.ink40 }} />}
                        {o.name}
                      </button>
                    </td>
                    <td className="px-3 py-2">
                      <span className="inline-flex items-center gap-1.5">
                        <Mono style={{ fontSize: 12, color: c.ink }}>{o.join_code}</Mono>
                        <button onClick={() => copy(o.join_code)} style={{ color: c.ink40, cursor: 'pointer' }} aria-label="Copy join code"><Copy size={12} /></button>
                      </span>
                    </td>
                    <td className="px-3 py-2"><Mono style={{ fontSize: 11.5, color: c.ink60 }}>{o.member_count}</Mono></td>
                    <td className="px-3 py-2">{o.pending_requests > 0 ? <Pill state="warn">{`${o.pending_requests} pending`}</Pill> : <Mono style={{ fontSize: 11.5, color: c.ink40 }}>0</Mono>}</td>
                    <td className="px-3 py-2"><Mono style={{ fontSize: 11, color: c.ink60 }}>{fmt(o.created_at)}</Mono></td>
                  </tr>
                  {expandedId === o.id && (
                    <tr style={{ borderBottom: `1px solid ${c.ruleSoft}` }}><td colSpan={5} style={{ padding: 0 }}>{renderDetail(o)}</td></tr>
                  )}
                </React.Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function UserSyncDetail({ user, detail, onReset, resetBusy, toast, onSectionChange, sectionBusyKey }) {
  const [rawOpen, setRawOpen] = useState(false);
  if (detail === 'loading' || detail == null) {
    return <div className="px-3 py-4"><Empty icon={Loader2} title="Loading user data…" /></div>;
  }
  if (detail.error) {
    return <div className="px-3 py-3" style={{ fontSize: 12.5, color: c.stamp }}>{detail.error}</div>;
  }
  const sync = detail.sync || { counts: {}, bookmarks: [], bookmarked_orgs: [], projects: [], templates: [], checklist: [], tender_column_prefs: {}, raw: {} };
  const activity = detail.recent_activity || [];
  const cnt = sync.counts || {};
  const hasAnySync = (sync.synced_at || 0) > 0 || Object.values(cnt).some((v) => v && v !== 0 && v !== false);
  const prefs = sync.tender_column_prefs || {};
  const Section = ({ title, children }) => (
    <div className="mb-3">
      <div style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, marginBottom: 6 }}>{title}</div>
      {children}
    </div>
  );

  const isOrgAdmin = user.org?.role === 'admin';
  return (
    <div className="px-3 py-3" style={{ background: c.paper, borderTop: `1px solid ${c.rule}` }}>
      <Card style={{ marginBottom: 10 }}>
        <Section title="Access">
          <SectionToggles value={user.permissions} disabled={isOrgAdmin} busyKey={sectionBusyKey}
            onChange={(key, v) => onSectionChange && onSectionChange(user, key, v)} />
          <div style={{ fontSize: 11.5, color: c.ink40, marginTop: 6 }}>
            {isOrgAdmin
              ? `Admin of ${user.org.name} — org admins always have every section.`
              : user.org
                ? `Member of ${user.org.name}. Data below is the organisation's shared pool.`
                : 'Individual account. A section turned off stops the app receiving that data; nothing stored is deleted.'}
          </div>
          {!isOrgAdmin && (
            <div style={{ fontSize: 11.5, color: c.ink40, marginTop: 2 }}>
              Portal search is off until granted here{user.org ? ' or by the organisation admin' : ''}.
            </div>
          )}
        </Section>
      </Card>
      <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
        <span style={{ fontSize: 12, color: c.ink60 }}>
          {sync.synced_at ? <>Last synced <Mono style={{ fontSize: 11.5 }}>{fmtDateTime(sync.synced_at * 1000)}</Mono></> : 'Never synced'}
        </span>
        <Btn size="sm" variant="danger" icon={Trash2} busy={resetBusy} disabled={!hasAnySync}
          onClick={() => onReset(user)}>Reset synced data</Btn>
      </div>

      {!hasAnySync ? (
        <Empty icon={Database} title="This user hasn't synced any data yet." />
      ) : (
        <>
          <StatStrip items={[
            ['Bookmarks', String(cnt.bookmarks || 0).padStart(2, '0'), c.indigo],
            ['Bkmk orgs', String(cnt.bookmarked_orgs || 0).padStart(2, '0'), c.indigo],
            ['Projects', String(cnt.projects || 0).padStart(2, '0'), c.seal],
            ['Templates', String(cnt.templates || 0).padStart(2, '0'), c.seal],
            ['Checklist', String(cnt.checklist || 0).padStart(2, '0'), c.ink60],
          ]} />

          <div className="grid gap-3 md:grid-cols-2 mt-3">
            <Card>
              <Section title={`Bookmarked tenders (${sync.bookmarks.length})`}>
                {sync.bookmarks.length === 0 ? <span style={{ fontSize: 12, color: c.ink40 }}>None</span> : (
                  <div style={{ maxHeight: 180, overflow: 'auto' }}>
                    {sync.bookmarks.map((b) => (
                      <div key={b.id} className="py-1" style={{ borderBottom: `1px solid ${c.ruleSoft}`, fontSize: 12 }}>
                        <Mono style={{ fontSize: 10.5, color: c.ink40 }}>#{b.tender_id || b.id}</Mono>{' '}
                        <span style={{ color: c.ink }}>{b.title || '—'}</span>
                        <span style={{ color: c.ink40 }}> · {b.org_chain || b.website_name || '—'}</span>
                      </div>
                    ))}
                  </div>
                )}
              </Section>
              <Section title={`Bookmarked organizations (${sync.bookmarked_orgs.length})`}>
                {sync.bookmarked_orgs.length === 0 ? <span style={{ fontSize: 12, color: c.ink40 }}>None</span> : (
                  <div className="flex flex-wrap gap-1">
                    {sync.bookmarked_orgs.map((name) => <Pill key={name} state="neutral">{name}</Pill>)}
                  </div>
                )}
              </Section>
            </Card>

            <Card>
              <Section title={`Projects (${sync.projects.length})`}>
                {sync.projects.length === 0 ? <span style={{ fontSize: 12, color: c.ink40 }}>None</span> : sync.projects.map((p, i) => (
                  <div key={p.id ?? i} className="py-1" style={{ borderBottom: `1px solid ${c.ruleSoft}`, fontSize: 12 }}>
                    <span style={{ color: c.ink }}>{p.title || '—'}</span>
                    <span style={{ color: c.ink40 }}> · {p.status || 'Active'}{p.client_name ? ` · ${p.client_name}` : ''}</span>
                  </div>
                ))}
              </Section>
              <Section title={`Templates (${sync.templates.length})`}>
                {sync.templates.length === 0 ? <span style={{ fontSize: 12, color: c.ink40 }}>None</span> : sync.templates.map((t, i) => (
                  <div key={t.id ?? i} className="py-1" style={{ borderBottom: `1px solid ${c.ruleSoft}`, fontSize: 12, color: c.ink }}>
                    {t.template_name || t.organization || t.description || '—'}
                  </div>
                ))}
              </Section>
              <Section title="Checklist / column prefs">
                <div style={{ fontSize: 12, color: c.ink60 }}>
                  {cnt.checklist || 0} checklist item{(cnt.checklist || 0) === 1 ? '' : 's'} · {(prefs.hiddenColumns || []).length} hidden column{(prefs.hiddenColumns || []).length === 1 ? '' : 's'} · {(prefs.columnOrder || []).length ? 'custom order' : 'default order'} · {Object.keys(prefs.columnWidths || {}).length} sized
                </div>
              </Section>
            </Card>
          </div>

          <Card style={{ marginTop: 12 }}>
            <div className="flex items-center justify-between">
              <button onClick={() => setRawOpen((v) => !v)} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer', background: 'none', border: 'none', padding: 0, fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60 }}>
                {rawOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />} Raw JSON
              </button>
              <button onClick={async () => { try { await navigator.clipboard.writeText(JSON.stringify(sync.raw, null, 2)); toast('Raw data copied'); } catch {} }} style={{ color: c.ink40, cursor: 'pointer' }} aria-label="Copy raw JSON"><Copy size={12} /></button>
            </div>
            {rawOpen && (
              <pre style={{ marginTop: 8, maxHeight: 320, overflow: 'auto', background: c.console, color: c.consoleInk || c.ink, fontFamily: mono, fontSize: 11, padding: 10, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                {JSON.stringify(sync.raw, null, 2)}
              </pre>
            )}
          </Card>
        </>
      )}

      <Card style={{ marginTop: 12 }}>
        <Section title={`Recent activity (${activity.length})`}>
          {activity.length === 0 ? <span style={{ fontSize: 12, color: c.ink40 }}>None recorded</span> : (
            <div style={{ maxHeight: 200, overflow: 'auto' }}>
              {activity.map((a, i) => (
                <div key={i} className="py-1 flex items-baseline justify-between gap-3" style={{ borderBottom: `1px solid ${c.ruleSoft}`, fontSize: 12 }}>
                  <Mono style={{ fontSize: 11, color: c.ink }}>{a.route}{a.tender_id ? ` · ${a.tender_id}` : ''}</Mono>
                  <Mono style={{ fontSize: 10.5, color: c.ink40, whiteSpace: 'nowrap' }}>{a.created_at ? fmtDateTime(a.created_at * 1000, { seconds: false }) : '—'}</Mono>
                </div>
              ))}
            </div>
          )}
        </Section>
      </Card>
    </div>
  );
}

function UsersPanel({ toast, base, adminKey }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [users, setUsers] = useState(null);
  const [loadError, setLoadError] = useState('');
  const loadingRef = useRef(false);
  const [refreshing, setRefreshing] = useState(false);
  const [busyId, setBusyId] = useState(null);
  const [filter, setFilter] = useState('all');
  const [revealed, setRevealed] = useState(() => new Set());
  const toggleReveal = (id) => setRevealed((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const [expandedId, setExpandedId] = useState(null);
  const expandedIdRef = useRef(null);
  useEffect(() => { expandedIdRef.current = expandedId; }, [expandedId]);
  const [details, setDetails] = useState({}); // id -> 'loading' | detailObj | { error }
  const [resetBusyId, setResetBusyId] = useState(null);
  const [orgs, setOrgs] = useState([]); // null = server has no /admin/orgs
  const [refreshTick, setRefreshTick] = useState(0);
  const [sectionBusy, setSectionBusy] = useState(null); // `${userId}:${section}`

  const fetchDetail = useCallback(async (id) => {
    setDetails((d) => ({ ...d, [id]: 'loading' }));
    try {
      const detail = await api.clientUserDetail(id); // WIRE: GET /admin/users/{id}
      setDetails((d) => ({ ...d, [id]: detail }));
    } catch (err) {
      setDetails((d) => ({ ...d, [id]: { error: err.message || 'Could not load user detail' } }));
    }
  }, [api]);

  const toggleExpand = (id) => {
    setExpandedId((cur) => {
      const next = cur === id ? null : id;
      if (next != null && !details[next]) fetchDetail(next);
      return next;
    });
  };

  const resetSync = async (u) => {
    if (!window.confirm(`Clear ${u.email}'s server-side synced data (bookmarks, projects, templates, checklist)?\n\nTheir app keeps its local copy and re-seeds the server on the next change.`)) return;
    setResetBusyId(u.id);
    try {
      await api.clientUserResetSync(u.id); // WIRE: POST /admin/users/{id}/reset-sync
      toast('Synced data cleared');
      await fetchDetail(u.id);
    } catch (err) {
      toast(err.message || 'Reset failed');
    } finally {
      setResetBusyId(null);
    }
  };

  const load = useCallback(async () => {
    if (loadingRef.current) return;
    loadingRef.current = true;
    setRefreshing(true);
    try {
      setLoadError('');
      const [userRows, orgRows] = await Promise.all([
        api.clientUsers(), // WIRE: GET /admin/users
        api.orgs().catch(() => null), // WIRE: GET /admin/orgs
      ]);
      setUsers(userRows);
      setOrgs(orgRows);
      setRefreshTick((t) => t + 1);
      // Also refresh the currently-open user's sync detail — the header
      // Refresh (and the 15s interval) otherwise only reload the list.
      const ex = expandedIdRef.current;
      if (ex != null) fetchDetail(ex);
    } catch (err) {
      const message = err.message || 'Could not load users';
      setLoadError(message);
      setUsers([]);
      toast(message);
    } finally {
      loadingRef.current = false;
      setRefreshing(false);
    }
  }, [api, toast, fetchDetail]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const act = async (id, kind) => {
    setBusyId(id);
    try {
      if (kind === 'suspend') await api.suspendClientUser(id); // WIRE: POST /admin/users/{id}/suspend
      else await api.reactivateClientUser(id); // WIRE: POST /admin/users/{id}/reactivate
      toast(kind === 'suspend' ? 'Account suspended' : 'Account reactivated');
      load();
    } catch (err) {
      toast(err.message || 'Action failed');
    } finally {
      setBusyId(null);
    }
  };

  const changeSection = async (u, key, value) => {
    setSectionBusy(`${u.id}:${key}`);
    try {
      const res = await api.setUserPermissions(u.id, { [key]: value }); // WIRE: PUT /admin/users/{id}/permissions
      setUsers((list) => (list || []).map((x) => (x.id === u.id ? { ...x, permissions: res.permissions } : x)));
      toast(`${SECTION_OPTIONS.find((s) => s.key === key)?.label || key} ${value ? 'on' : 'off'} for ${u.email}`);
    } catch (err) {
      toast(err.message || 'Could not change access');
    } finally {
      setSectionBusy(null);
    }
  };

  if (!users) return <Panel code="USR" title="Users"><Card><Empty icon={Loader2} title="Loading accounts…" /></Card></Panel>;

  const counts = users.reduce((a, u) => ({ ...a, [u.status]: (a[u.status] || 0) + 1 }), {});
  const shown = filter === 'all' ? users
    : (filter === 'individual' || filter === 'organisation') ? users.filter((u) => (u.account_type || 'individual') === filter)
    : users.filter((u) => u.status === filter);
  const fmt = (ts) => (ts ? fmtDateTime(ts * 1000) : '—');

  return (
    <Panel
      code="USR" title="Users" note="Every account signed in from the client app"
      right={<Btn size="sm" icon={RefreshCw} busy={refreshing} onClick={load}>Refresh</Btn>}
    >
      {loadError && (
        <Card style={{ marginBottom: 10 }}>
          <div className="flex items-center gap-2 p-3" style={{ background: c.amberSoft, border: `1px solid #E4CFA4` }}>
            <AlertTriangle size={14} style={{ color: c.amber }} />
            <span style={{ fontSize: 12.5, color: c.amber }}>{loadError}</span>
          </div>
        </Card>
      )}
      <StatStrip items={[
        ['Active', String(counts.active || 0).padStart(2, '0'), c.seal],
        ['Suspended', String(counts.suspended || 0).padStart(2, '0'), c.stamp],
        ['Total', String(users.length).padStart(2, '0'), c.ink60],
      ]} />

      <OrgsCard api={api} toast={toast} users={users} orgs={orgs} refreshTick={refreshTick} onChanged={load} />

      <div className="flex flex-wrap gap-1.5 mb-3">
        {['all', 'active', 'suspended', 'individual', 'organisation'].map((f) => (
          <button key={f} onClick={() => setFilter(f)}
            style={{
              fontFamily: mono, fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', padding: '4px 10px',
              background: filter === f ? c.ink : c.card, color: filter === f ? '#fff' : c.ink60,
              border: `1px solid ${filter === f ? c.ink : c.rule}`, cursor: 'pointer',
            }}>{f}</button>
        ))}
      </div>

      <Card pad={false}>
        {shown.length === 0 ? (
          <Empty icon={Users} title="No accounts in this state." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full" style={{ borderCollapse: 'collapse' }}>
              <thead>
                <tr style={{ background: c.paper }}>
                  {['Email', 'Name', 'Account', 'Password', 'Status', 'Created', 'Last seen', 'Activity', ''].map((th) => (
                    <th key={th} className="text-left px-3 py-2" style={{ fontFamily: mono, fontSize: 10, letterSpacing: '0.1em', textTransform: 'uppercase', color: c.ink60, borderBottom: `1px solid ${c.rule}`, fontWeight: 500 }}>{th}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shown.map((u) => (
                  <React.Fragment key={u.id}>
                  <tr style={{ borderBottom: `1px solid ${expandedId === u.id ? 'transparent' : c.ruleSoft}` }}>
                    <td className="px-3 py-2" style={{ fontSize: 12.5, color: c.ink }}>
                      <button onClick={() => toggleExpand(u.id)} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: 'none', border: 'none', padding: 0, cursor: 'pointer', color: c.ink }} aria-label="Show user data">
                        {expandedId === u.id ? <ChevronDown size={13} style={{ color: c.ink40 }} /> : <ChevronRight size={13} style={{ color: c.ink40 }} />}
                        {u.email}
                      </button>
                    </td>
                    <td className="px-3 py-2" style={{ fontSize: 12.5, color: c.ink60 }}>{u.display_name || '—'}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {u.org ? (
                        <Pill state={u.org.role === 'admin' ? 'info' : 'neutral'}>{`${u.org.name} · ${u.org.role === 'admin' ? 'Admin' : 'Member'}`}</Pill>
                      ) : (
                        <span style={{ fontSize: 12, color: c.ink60 }}>Individual</span>
                      )}
                    </td>
                    <td className="px-3 py-2" style={{ fontSize: 12, color: c.ink60 }}>
                      {u.password == null ? (
                        <span style={{ color: c.ink40 }}>— not captured</span>
                      ) : (
                        <span className="inline-flex items-center gap-1.5">
                          <Mono style={{ fontSize: 12 }}>{revealed.has(u.id) ? u.password : '••••••••'}</Mono>
                          <button onClick={() => toggleReveal(u.id)} style={{ color: c.ink40, cursor: 'pointer' }} aria-label="Show or hide password"><Eye size={12} /></button>
                          <button onClick={async () => { try { await navigator.clipboard.writeText(u.password); toast('Password copied'); } catch {} }} style={{ color: c.ink40, cursor: 'pointer' }} aria-label="Copy password"><Copy size={12} /></button>
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2"><Pill state={u.status === 'active' ? 'ok' : 'error'}>{u.status}</Pill></td>
                    <td className="px-3 py-2"><Mono style={{ fontSize: 11, color: c.ink60 }}>{fmt(u.created_at)}</Mono></td>
                    <td className="px-3 py-2"><Mono style={{ fontSize: 11, color: c.ink60 }}>{fmt(u.last_seen_at)}</Mono></td>
                    <td className="px-3 py-2"><Mono style={{ fontSize: 11.5, color: c.ink60 }}>{u.activity_count}</Mono></td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      {u.status === 'active' ? (
                        <Btn size="sm" variant="danger" icon={Ban} busy={busyId === u.id} onClick={() => act(u.id, 'suspend')}>Suspend</Btn>
                      ) : (
                        <Btn size="sm" icon={Check} busy={busyId === u.id} onClick={() => act(u.id, 'reactivate')}>Reactivate</Btn>
                      )}
                    </td>
                  </tr>
                  {expandedId === u.id && (
                    <tr style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                      <td colSpan={9} style={{ padding: 0 }}>
                        <UserSyncDetail
                          user={u}
                          detail={details[u.id]}
                          onReset={resetSync}
                          resetBusy={resetBusyId === u.id}
                          toast={toast}
                          onSectionChange={changeSection}
                          sectionBusyKey={sectionBusy && sectionBusy.startsWith(`${u.id}:`) ? sectionBusy.split(':')[1] : null}
                        />
                      </td>
                    </tr>
                  )}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </Panel>
  );
}

function DbPanel({ toast, env, base, adminKey, dbUrl, localScope }) {
  const api = useMemo(() => createApi(base, adminKey), [base, adminKey]);
  const [d, setD] = useState(null);
  const [busy, setBusy] = useState(false);
  const isLocalDb = env === 'local' && localScope === 'local';

  const load = useCallback(() => {
    api.dbStats().then(setD).catch((err) => toast(err.message || 'Could not read database stats')); // WIRE: GET /admin/db/stats
  }, [api, toast]);
  useEffect(() => { load(); }, [load]);

  const backup = async () => {
    setBusy(true);
    try {
      await api.dbAction('backup'); // WIRE: POST /admin/db/backup
      toast('Backup finished');
      load();
    } catch (err) {
      toast(err.message || 'Backup failed');
    }
    setBusy(false);
  };

  if (!d) return <Panel code="DB" title="Database"><Card><Empty icon={Loader2} title="Reading database…" /></Card></Panel>;

  const maxRows = Math.max(...d.tables.map((t) => t.rows));

  return (
    <Panel
      code="DB" title="Database" note={isLocalDb ? 'Local Postgres — not the shared one' : 'Managed Postgres'}
      right={<Btn size="sm" icon={HardDrive} busy={busy} onClick={backup}>Back up now</Btn>}
    >
      {isLocalDb && (
        <div className="flex items-center gap-2 p-3 mb-4" style={{ background: c.amberSoft, border: `1px solid #E4CFA4` }}>
          <AlertTriangle size={14} style={{ color: c.amber }} />
          <span style={{ fontSize: 12.5, color: c.amber }}>
            Showing <Mono style={{ fontSize: 12 }}>{dbUrl}</Mono> — the numbers below won't match Production. Switch back to "Server only" in Settings → Connection to see the shared database.
          </span>
        </div>
      )}
      <Card style={{ marginBottom: 10 }}>
        <div className="grid gap-x-10 md:grid-cols-2">
          <div>
            <RegisterRow label="Engine" value={d.engine} />
            <RegisterRow label="Instance" value={d.host} />
          </div>
          <div>
            <RegisterRow label="Size on disk" value={fmtBytes(d.sizeBytes)} />
            <RegisterRow label="Connections" value={`${d.pool.active} active · ${d.pool.idle} idle · max ${d.pool.max}`} />
          </div>
        </div>
        <div className="mt-3 pt-3 flex items-center gap-2" style={{ borderTop: `1px solid ${c.ruleSoft}` }}>
          <ShieldCheck size={13} style={{ color: c.seal }} />
          <span style={{ fontSize: 12.5, color: c.ink60 }}>Schema is up to date at</span>
          <Mono style={{ fontSize: 12, color: c.ink }}>{d.migration}</Mono>
        </div>
      </Card>

      <div className="grid gap-3 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card>
            <SubHead>Tables</SubHead>
            {d.tables.map((t) => (
              <div key={t.name} className="py-2" style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
                <div className="flex items-baseline justify-between gap-3 mb-1.5">
                  <Mono style={{ fontSize: 12.5, color: c.ink }}>{t.name}</Mono>
                  <span className="flex items-baseline gap-3">
                    <Mono style={{ fontSize: 12, color: c.ink }}>{t.rows.toLocaleString('en-IN')} rows</Mono>
                    <Mono style={{ fontSize: 11.5, color: c.ink40, width: 62, textAlign: 'right' }}>{fmtBytes(t.size)}</Mono>
                  </span>
                </div>
                <Bar pct={(t.rows / maxRows) * 100} tone={c.indigo} h={3} />
              </div>
            ))}
          </Card>
        </div>

        <Card>
          <SubHead>Recent backups</SubHead>
          {d.backups.map((b) => (
            <div key={b.id} className="flex items-center justify-between gap-2 py-2" style={{ borderBottom: `1px solid ${c.ruleSoft}` }}>
              <div className="min-w-0">
                <Mono style={{ fontSize: 12, color: c.ink, display: 'block' }}>
                  {fmtDateTime(b.at, { seconds: false })}
                </Mono>
                <span style={{ fontSize: 11, color: c.ink40 }}>{b.kind} · {fmtBytes(b.size)}</span>
              </div>
              <Btn size="sm" variant="ghost" onClick={() => toast(`Restore from ${b.id} — confirm in the next step`)}>Restore</Btn>
            </div>
          ))}
        </Card>
      </div>
    </Panel>
  );
}

/* ═══════════════════════════ SHELL ══════════════════════════════════════ */

/* ─── Bid Agent ────────────────────────────────────────────────────────────
   Reads tender documents into bid packs for client apps (Server UI/server/
   API_CHANGES.md §5). Here: the Claude key / model it uses, the employers it
   has learned (section names, form codes) and its form-template library.
   Routes: /admin/bid-agent/*. A 404 means the server doesn't have it yet. */
/* Console chat with the Bid Agent on any tender (by its server row id), to test
   answers and training. It reads and answers only; saving is done in the apps. */
// initialTenderId opens that tender straight away (Tender AI → "Ask the agent");
// bare drops the panel header when it sits inside another panel.
function BidAgentConsoleChat({ base, adminKey, toast, initialTenderId = 0, initialTenderRef = '', bare = false }) {
  // The operator types the portal tender ID; the chat itself is keyed by the row id.
  const [tid, setTid] = useState(initialTenderRef || '');
  const [active, setActive] = useState(0);
  const [activeInfo, setActiveInfo] = useState(null);
  const [matches, setMatches] = useState([]);
  const [finding, setFinding] = useState(false);
  const [chat, setChat] = useState({ messages: [], status: 'idle', progress: '', partial: '' });
  const [msg, setMsg] = useState('');
  const [busy, setBusy] = useState(false);
  const path = (id) => `/admin/bid-agent/tenders/${Number(id)}/chat`;
  const refresh = useCallback(async (id) => {
    const r = await apiFetch(base, path(id), { adminKey });
    setChat(r);
    return r;
  }, [base, adminKey]);
  useEffect(() => {
    if (!active || chat.status !== 'working') return undefined;
    const t = setInterval(() => { refresh(active).catch(() => {}); }, 1000);
    return () => clearInterval(t);
  }, [active, chat.status, refresh]);
  const openRow = async (row) => {
    try { await refresh(row.id); setActive(row.id); setActiveInfo(row); setMatches([]); } catch (e) { toast(`Tender ${row.tender_id || row.id}: ${e.message}`); }
  };
  const open = async () => {
    const ref = tid.trim();
    if (!ref) return;
    setFinding(true);
    try {
      const r = await apiFetch(base, `/admin/bid-agent/tender-lookup?tender_id=${encodeURIComponent(ref)}`, { adminKey });
      const items = r.items || [];
      if (items.length === 0) { setMatches([]); toast(`No tender with ID ${ref}`); }
      else if (items.length === 1) await openRow(items[0]);
      else setMatches(items); // same ID on more than one portal: let the operator pick
    } catch (e) {
      toast(/not found|404/i.test(String(e.message)) ? 'This server needs the latest update to find tenders by ID.' : `Tender ${ref}: ${e.message}`);
    } finally { setFinding(false); }
  };
  useEffect(() => {
    if (!initialTenderId) return;
    setTid(initialTenderRef || '');
    refresh(initialTenderId).then(() => { setActive(initialTenderId); setActiveInfo({ id: initialTenderId, tender_id: initialTenderRef }); setMatches([]); })
      .catch((e) => toast(`Tender ${initialTenderRef || initialTenderId}: ${e.message}`));
  }, [initialTenderId, initialTenderRef, refresh, toast]);
  const send = async () => {
    if (!msg.trim() || !active) return;
    setBusy(true);
    try { setChat(await apiFetch(base, path(active), { method: 'POST', adminKey, body: { message: msg.trim() } })); setMsg(''); } catch (e) { toast(`Failed: ${e.message}`); } finally { setBusy(false); }
  };
  const clear = async () => {
    try { setChat(await apiFetch(base, path(active), { method: 'DELETE', adminKey })); } catch (e) { toast(`Failed: ${e.message}`); }
  };
  const working = chat.status === 'working';
  const body = (
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <FormSlot label="Tender ID">
            <span onKeyDown={(e) => { if (e.key === 'Enter') open(); }}><TextIn value={tid} onChange={setTid} placeholder="e.g. 2026_PWD_123456_1" w={260} /></span>
            <Btn icon={MessageSquare} busy={finding} onClick={open}>Start chat</Btn>
            {active > 0 && chat.messages.length > 0 && !working && <Btn variant="danger" icon={Trash2} onClick={clear}>Clear</Btn>}
          </FormSlot>
          {active > 0 && activeInfo && (
            <FormSlot>
              <span style={{ fontSize: 12.5, color: c.ink60 }}>
                Chatting on <Mono style={{ color: c.ink }}>{activeInfo.tender_id || `row ${activeInfo.id}`}</Mono>{activeInfo.title ? ` · ${activeInfo.title}` : ''}{activeInfo.website ? ` · ${activeInfo.website}` : ''}
              </span>
            </FormSlot>
          )}
        </div>
        {matches.length > 1 && (
          <div className="mt-3" style={{ border: `1px solid ${c.ruleSoft}` }}>
            <div style={{ fontSize: 12, color: c.ink60, padding: '6px 8px' }}>This tender ID is on more than one portal. Pick one:</div>
            {matches.map((m) => (
              <div key={m.id} className="flex items-center justify-between gap-3" style={{ padding: '6px 8px', borderTop: `1px solid ${c.ruleSoft}` }}>
                <span style={{ fontSize: 12.5 }}>{m.title || m.tender_id} <Mono style={{ fontSize: 10.5, color: c.ink40 }}>{m.website}{m.closing_date ? ` · closes ${m.closing_date}` : ''}</Mono></span>
                <Btn size="sm" icon={MessageSquare} onClick={() => openRow(m)}>Chat</Btn>
              </div>
            ))}
          </div>
        )}
        {active > 0 && (
          <div className="mt-3">
            <div style={{ maxHeight: 420, overflow: 'auto', border: `1px solid ${c.ruleSoft}`, padding: 8, userSelect: 'text' }}>
              {!chat.messages.length && <p style={{ fontSize: 12, color: c.ink60 }}>No messages yet.</p>}
              {chat.messages.map((m) => (
                <div key={m.id} style={{ marginBottom: 8, textAlign: m.role === 'user' ? 'right' : 'left' }}>
                  <div style={{ display: 'inline-block', maxWidth: '85%', whiteSpace: 'pre-wrap', fontSize: 12.5, padding: '5px 8px', background: m.role === 'user' ? c.indigo : c.ruleSoft, color: m.role === 'user' ? '#fff' : c.ink, textAlign: 'left' }}>{m.text}</div>
                  {(m.cards || []).filter((cd) => cd.type === 'table').map((cd, i) => (
                    <div key={i} style={{ fontSize: 11.5, color: c.ink60, marginTop: 2 }}>[{cd.title}: {cd.rows.length} rows]</div>
                  ))}
                </div>
              ))}
              {working && <div style={{ fontSize: 12, color: c.ink60, whiteSpace: 'pre-wrap' }}>{chat.partial || chat.progress || 'Working…'}</div>}
            </div>
            <div className="mt-2 flex gap-2">
              <input value={msg} onChange={(e) => setMsg(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') send(); }} disabled={working}
                placeholder="Ask about this tender…" style={{ flex: 1, fontFamily: mono, fontSize: 12.5, padding: '5px 8px', color: c.ink, background: c.card, border: `1px solid ${c.rule}`, outline: 'none' }} />
              <Btn variant="primary" onClick={send} busy={busy || working}>Send</Btn>
            </div>
          </div>
        )}
      </Card>
  );
  if (bare) return body;
  return <Panel code="ASK" title="Try the agent" note="Chat on any tender to test answers and instructions (read only)">{body}</Panel>;
}

/* Tender Screener ("Tenders for you"): a separate service next to the backend that
   picks tenders per user. This tab switches it on/off, sets its free AI providers,
   and builds the rulebook from training tenders the operator chooses. */
const WT_LABEL = { building: 'Buildings', road: 'Roads', bridge: 'Bridges', metro: 'Metro', water_supply: 'Water supply', drainage: 'Drainage', electrical: 'Electrical', mechanical: 'Mechanical', marine: 'Marine', railway: 'Railway', other: 'Other' };
// Work types added in the console come from the server (work_type_labels) and are merged into WT_LABEL.
const BUILTIN_WT = new Set(Object.keys(WT_LABEL));
const mergeWtLabels = (r) => { if (r && r.work_type_labels) Object.assign(WT_LABEL, r.work_type_labels); return r; };
const tiersText = (r) => ((r?.similar?.tiers) || []).map((t) => `${t.count}×${t.pct}%`).join(' / ') || '—';
const turnoverText = (r) => {
  const t = r?.turnover || {};
  if (!t.basis) return '—';
  if (t.basis === 'fixed') return `₹${t.amount_cr} Cr (avg ${t.years || 5}y)`;
  return `${t.basis === 'avg' ? 'avg' : 'total'} ${t.years || 5}y ≥ ${t.pct}%`;
};
const parseTiers = (s) => String(s || '').split(/[,/]/).map((x) => x.trim()).filter(Boolean).map((x) => {
  const m = x.match(/(\d+)\s*[x×*]\s*(\d+(?:\.\d+)?)/i);
  return m ? { count: Number(m[1]), pct: Number(m[2]) } : null;
}).filter(Boolean);
const ago = (ts) => {
  if (!ts) return 'never';
  const s = Math.max(0, Date.now() / 1000 - Number(ts));
  return s < 90 ? `${Math.round(s)} s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 172800 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
};

// Tender Screener state for the Tender AI tab: config + stats, the 404 "not installed" flag,
// and a busy-guarded action helper. Polls every 30 s while `poll` is on.
function useScreener(base, adminKey, toast, poll) {
  const [cfg, setCfg] = useState(null);
  const [stats, setStats] = useState(null);
  const [err, setErr] = useState('');
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState('');
  const [newKey, setNewKey] = useState('');
  const call = useCallback((path, opts = {}) => apiFetch(base, `/admin/bid-agent/screener${path}`, { adminKey, ...opts }), [base, adminKey]);

  const load = useCallback(async () => {
    setErr('');
    try {
      const [c, s] = await Promise.all([call(''), call('/stats')]);
      mergeWtLabels(c);
      setCfg(c); setStats(s); setMissing(false);
    } catch (e) {
      const msg = String(e?.message || e);
      setMissing(/not found|404/i.test(msg)); setErr(msg);
    }
  }, [call]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (!poll) return undefined; const t = setInterval(load, 30000); return () => clearInterval(t); }, [load, poll]);

  const act = async (label, fn, done) => {
    setBusy(label);
    try { const r = await fn(); if (done) toast(done); return r; } catch (e) { toast(`${label} failed: ${e.message}`); return null; } finally { setBusy(''); }
  };
  return { cfg, setCfg, stats, err, missing, busy, newKey, setNewKey, call, load, act };
}

function ScreenerMissing({ onRetry }) {
  return <Card><Empty icon={Filter} title="This server doesn't have the Tender Screener yet. Install the latest bid_agent and deploy." action={<Btn icon={RefreshCw} onClick={onRetry}>Check again</Btn>} /></Card>;
}

function ScreenerStatus({ s, toast }) {
  const { cfg, stats, busy, newKey, call, act, load, setCfg, setNewKey } = s;
  const hb = cfg.heartbeat || {};
  return (
    <Card>
      <div className="flex items-center justify-between gap-3 mb-3">
        <SubHead>Screener service</SubHead>
        <div className="flex items-center gap-2">
          <span style={{ fontSize: 12.5, color: c.ink60 }}>{cfg.enabled ? 'On' : 'Off'}</span>
          <Toggle checked={!!cfg.enabled} disabled={!!busy} onChange={(on) => act('Switch', async () => setCfg(await call('', { method: 'PUT', body: { enabled: on } })), on ? 'Tender Screener switched on' : 'Tender Screener switched off')} />
        </div>
      </div>
      <RegisterRow label="Switch" value={cfg.enabled ? 'on' : 'off'} tone={cfg.enabled ? c.seal : c.ink60} />
      <RegisterRow label="Last contact" value={ago(hb.at)} tone={cfg.online ? c.seal : c.amber} />
      <RegisterRow label="Last screening" value={ago(hb.last_run)} />
      <RegisterRow label="AI answers (last run)" value={Object.entries(hb.ai || {}).map(([k, n]) => `${k} ${n}`).join(' · ') || 'keywords only'} />
      <RegisterRow label="This week" value={`${stats?.week?.tenders || 0} tenders`} />
      {hb.builder && <RegisterRow label="Rulebook builder" value={hb.builder.message || `${hb.builder.read || 0} read · ${hb.builder.proposed || 0} proposed`} />}
      {(hb.errors || []).length > 0 && (
        <div className="mt-3" style={{ fontSize: 11.5, color: c.stamp, fontFamily: mono }}>{hb.errors.slice(-5).map((e, i) => <div key={i}>{e}</div>)}</div>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Btn icon={Play} busy={busy === 'Run'} onClick={() => act('Run', () => call('/run-now', { method: 'POST' }), 'Runs within a minute')}>Run now</Btn>
        <Btn icon={RotateCcw} busy={busy === 'Rescreen'} onClick={() => act('Rescreen', () => call('/rescreen', { method: 'POST' }), 'All open tenders will be screened again')}>Re-screen all open tenders</Btn>
      </div>
      <div className="mt-4"><SubHead>Screener key</SubHead></div>
      <p style={{ fontSize: 12, color: c.ink60 }}>The service authenticates with this key. {cfg.key_set ? 'A key is set.' : 'No key yet.'} After creating one, put it in <Mono>deploy/oci/.env</Mono> as <Mono>SCREENER_KEY=…</Mono> and redeploy. Rotating it disconnects the service until the new key is deployed.</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Btn icon={Key} busy={busy === 'Key'} onClick={() => { if (cfg.key_set && !window.confirm('Replace the screener key? The running service stops until the new key is deployed.')) return; act('Key', async () => { const r = await call('/key', { method: 'POST' }); setNewKey(r.key); load(); }); }}>{cfg.key_set ? 'Rotate key' : 'Create key'}</Btn>
        {newKey && <><Mono style={{ fontSize: 11.5, background: c.paper, padding: '3px 6px', userSelect: 'all' }}>{newKey}</Mono><Btn icon={Copy} size="sm" onClick={() => { navigator.clipboard?.writeText(newKey); toast('Key copied'); }}>Copy</Btn></>}
      </div>
    </Card>
  );
}

// Rows the server always lists; removing one would only bring it back, so they can't be removed.
const AI_DEFAULT_ROWS = ['groq', 'gemini', 'openrouter', 'ollama', 'anthropic', 'openai'];
const aiSlug = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 30) || 'model';

function ScreenerProviders({ cfg, setCfg, call, toast }) {
  const [rows, setRows] = useState(() => (cfg.providers || []).map((p) => ({ ...p, api_key: undefined, keyIn: '' })));
  const [opts, setOpts] = useState(cfg.options || {});
  const [saving, setSaving] = useState(false);
  const [tests, setTests] = useState({});
  const set = (i, patch) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const move = (i, d) => setRows((rs) => { const a = [...rs]; const j = i + d; if (j < 0 || j >= a.length) return a; [a[i], a[j]] = [a[j], a[i]]; return a; });
  const add = () => setRows((rs) => [...rs, { name: '', label: '', base_url: '', model: '', enabled: true, keyIn: '', isNew: true, tmpId: `new-${Date.now()}` }]);
  const remove = (i) => setRows((rs) => rs.filter((_, j) => j !== i));
  const save = async () => {
    // New rows get an internal name from their label: custom-<slug>, unique.
    const taken = new Set(rows.filter((r) => !r.isNew).map((r) => r.name));
    const named = rows.map((r) => {
      if (!r.isNew) return r;
      let name = `custom-${aiSlug(r.label || r.model)}`;
      for (let n = 2; taken.has(name); n += 1) name = `custom-${aiSlug(r.label || r.model)}-${n}`;
      taken.add(name);
      return { ...r, name };
    });
    const bad = named.find((r) => !String(r.label || r.name).trim() || !String(r.base_url || '').trim() || !String(r.model || '').trim());
    if (bad) { toast('Every model needs a name, a base URL and a model'); return; }
    setSaving(true);
    try {
      const providers = named.map((r) => ({ name: r.name, label: (r.label || r.name).trim(), base_url: r.base_url.trim(), model: r.model.trim(), enabled: !!r.enabled, ...(r.keyIn ? { api_key: r.keyIn } : r.removeKey ? { api_key: '' } : {}) }));
      const out = await call('', { method: 'PUT', body: { providers, options: { batch_size: Number(opts.batch_size) || 50, rpm: Number(opts.rpm) || 20, borderline_pct: Number(opts.borderline_pct) || 10 } } });
      setCfg(out); setRows(out.providers.map((p) => ({ ...p, keyIn: '' }))); toast('AI models saved');
    } catch (e) { toast(`Save failed: ${e.message}`); } finally { setSaving(false); }
  };
  const test = async (name) => {
    setTests((t) => ({ ...t, [name]: { busy: true } }));
    try { const r = await call('/test-provider', { method: 'POST', body: { name } }); setTests((t) => ({ ...t, [name]: r })); } catch (e) { setTests((t) => ({ ...t, [name]: { ok: false, error: e.message } })); }
  };
  const th = { fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '6px 8px', borderBottom: `1px solid ${c.rule}` };
  const td = { fontSize: 12.5, padding: '6px 8px', borderBottom: `1px solid ${c.ruleSoft}`, verticalAlign: 'top' };
  return (
    <Card>
      <SubHead>Used by the agent and the screener, tried in this order; on a rate limit or error the next one is used, then keywords</SubHead>
      <div style={{ overflowX: 'auto' }}>
        <table className="w-full" style={{ borderCollapse: 'collapse', minWidth: 960 }}>
          <thead><tr><th style={th}>On</th><th style={th}>Provider</th><th style={th}>Base URL</th><th style={th}>Model</th><th style={th}>API key</th><th style={th}>Order</th><th style={th}>Test</th><th style={th} /></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={r.tmpId || r.name}>
                <td style={td}><Toggle checked={!!r.enabled} onChange={(on) => set(i, { enabled: on })} /></td>
                <td style={td}>
                  {AI_DEFAULT_ROWS.includes(r.name)
                    ? <div style={{ fontWeight: 500 }}>{r.label || r.name}</div>
                    : <TextIn value={r.label || ''} onChange={(x) => set(i, { label: x })} placeholder="Name, e.g. DeepSeek" w={170} />}
                  {!r.isNew && <Mono style={{ fontSize: 10.5, color: c.ink40 }}>{r.name}</Mono>}
                </td>
                <td style={td}><TextIn value={r.base_url} onChange={(x) => set(i, { base_url: x })} placeholder="https://…/v1" w={260} /></td>
                <td style={td}><TextIn value={r.model} onChange={(x) => set(i, { model: x })} placeholder="model id" w={200} /></td>
                <td style={td}>
                  <TextIn type="password" value={r.keyIn} onChange={(x) => set(i, { keyIn: x, removeKey: false })} placeholder={r.api_key_set ? `set (${r.api_key_hint})` : r.name === 'ollama' ? 'not needed' : 'paste key'} w={170} />
                  {r.api_key_set && <button className="ml-2 underline" style={{ fontSize: 11, color: r.removeKey ? c.stamp : c.ink60 }} onClick={() => set(i, { removeKey: !r.removeKey, keyIn: '' })}>{r.removeKey ? 'will remove' : 'remove'}</button>}
                </td>
                <td style={td}><Btn size="sm" onClick={() => move(i, -1)} disabled={i === 0}>↑</Btn> <Btn size="sm" onClick={() => move(i, 1)} disabled={i === rows.length - 1}>↓</Btn></td>
                <td style={td}>
                  <Btn size="sm" icon={Zap} busy={tests[r.name]?.busy} disabled={r.isNew} onClick={() => test(r.name)}>Test</Btn>
                  {tests[r.name] && !tests[r.name].busy && tests[r.name].ok !== undefined && (
                    <div style={{ fontSize: 11, marginTop: 4, color: tests[r.name].ok ? c.seal : c.stamp, maxWidth: 260, wordBreak: 'break-word' }}>
                      {tests[r.name].ok ? `${tests[r.name].ms} ms · ${tests[r.name].answer}` : tests[r.name].error}
                    </div>
                  )}
                </td>
                <td style={{ ...td, textAlign: 'right' }}>
                  {!AI_DEFAULT_ROWS.includes(r.name) && <Btn size="sm" variant="danger" icon={Trash2} onClick={() => remove(i)} />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-2"><Btn icon={Plus} onClick={add}>Add model</Btn></div>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <Field label="Titles per AI request" stacked><TextIn value={String(opts.batch_size ?? 50)} onChange={(x) => setOpts((o) => ({ ...o, batch_size: x }))} w={90} /></Field>
        <Field label="Max requests / minute" stacked><TextIn value={String(opts.rpm ?? 20)} onChange={(x) => setOpts((o) => ({ ...o, rpm: x }))} w={90} /></Field>
        <Field label="Borderline margin %" stacked><TextIn value={String(opts.borderline_pct ?? 10)} onChange={(x) => setOpts((o) => ({ ...o, borderline_pct: x }))} w={90} /></Field>
        <Btn variant="primary" icon={Check} busy={saving} onClick={save}>Save</Btn>
      </div>
    </Card>
  );
}

function ScreenerRulebook({ call, toast, workTypes }) {
  const [status, setStatus] = useState('proposed');
  const [rules, setRules] = useState([]);
  const [open, setOpen] = useState(null);
  const [edit, setEdit] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const load = useCallback(async () => {
    try { setRules((await call(`/rules?status=${status}`)).rules || []); } catch (e) { toast(e.message); }
  }, [call, status, toast]);
  useEffect(() => { load(); }, [load]);
  const action = async (r, a) => { try { await call(`/rules/${r.id}/${a}`, { method: 'POST' }); toast(a === 'approve' ? 'Rule approved' : a === 'reject' ? 'Rule rejected' : 'Re-learning queued'); load(); } catch (e) { toast(e.message); } };
  const showEvidence = async (r) => {
    if (open === r.id) { setOpen(null); return; }
    setOpen(r.id); setEvidence(null);
    try { setEvidence(await call(`/rules/${r.id}/evidence`)); } catch (e) { toast(e.message); }
  };
  const saveEdit = async (approve) => {
    try {
      const body = { dept_name: edit.dept_name, dept_pattern: edit.dept_pattern, work_type: edit.work_type, note: edit.note || '',
        similar: { tiers: parseTiers(edit.tiers) },
        turnover: edit.basis ? (edit.basis === 'fixed' ? { basis: 'fixed', amount_cr: Number(edit.amount) || 0, years: Number(edit.years) || 5 } : { basis: edit.basis, pct: Number(edit.pct) || 0, years: Number(edit.years) || 5 }) : {} };
      const r = edit.id ? await call(`/rules/${edit.id}`, { method: 'PUT', body }) : await call('/rules', { method: 'POST', body });
      if (approve) await call(`/rules/${r.id}/approve`, { method: 'POST' });
      toast(approve ? 'Rule saved and approved' : 'Rule saved'); setEdit(null); load();
    } catch (e) { toast(`Save failed: ${e.message}`); }
  };
  const startEdit = (r) => setEdit({ id: r?.id, dept_name: r?.dept_name || '', dept_pattern: r?.dept_pattern || '', work_type: r?.work_type || 'building', tiers: (r?.similar?.tiers || []).map((t) => `${t.count}x${t.pct}`).join(', '), basis: r?.turnover?.basis || 'avg', pct: r?.turnover?.pct ?? '', years: r?.turnover?.years ?? 5, amount: r?.turnover?.amount_cr ?? '', note: r?.note || '' });
  const th = { fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '6px 8px', borderBottom: `1px solid ${c.rule}` };
  const td = { fontSize: 12.5, padding: '6px 8px', borderBottom: `1px solid ${c.ruleSoft}`, verticalAlign: 'top' };
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 mb-3">
        {['proposed', 'changed', 'varies', 'approved', 'rejected'].map((s) => (
          <button key={s} onClick={() => setStatus(s)} style={{ fontFamily: mono, fontSize: 11, padding: '3px 9px', border: `1px solid ${status === s ? c.indigo : c.rule}`, background: status === s ? c.indigoSoft : c.card, color: status === s ? c.indigo : c.ink60, textTransform: 'capitalize' }}>{s === 'changed' ? 'Changed?' : s}</button>
        ))}
        <span className="flex-1" />
        <Btn size="sm" icon={Plus} onClick={() => startEdit(null)}>Add a rule by hand</Btn>
      </div>
      <p style={{ fontSize: 12, color: c.ink60, marginBottom: 8 }}>Rules are learned from the Training set and apply only once approved. Similar works are written as count × % of the tender value (e.g. 1×60%, 2×40%, 3×30%). Department patterns (comma separated) also match other spellings in the portal's organisation name.</p>
      {edit && (
        <div className="mb-3 p-3" style={{ border: `1px solid ${c.indigo}`, background: c.indigoSoft }}>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Department" stacked><TextIn value={edit.dept_name} onChange={(x) => setEdit((e) => ({ ...e, dept_name: x }))} w={260} /></Field>
            <Field label="Also matches (comma separated)" stacked><TextIn value={edit.dept_pattern} onChange={(x) => setEdit((e) => ({ ...e, dept_pattern: x }))} w={260} placeholder="BMC, Municipal Corporation of Greater Mumbai" /></Field>
            <Field label="Work type" stacked><Select value={edit.work_type} onChange={(x) => setEdit((e) => ({ ...e, work_type: x }))} options={(workTypes || []).map((w) => ({ value: w, label: WT_LABEL[w] || w }))} /></Field>
          </div>
          <div className="flex flex-wrap items-end gap-2 mt-2">
            <Field label="Similar works (count×%)" stacked><TextIn value={edit.tiers} onChange={(x) => setEdit((e) => ({ ...e, tiers: x }))} w={200} placeholder="1x60, 2x40, 3x30" /></Field>
            <Field label="Turnover basis" stacked><Select value={edit.basis} onChange={(x) => setEdit((e) => ({ ...e, basis: x }))} options={[{ value: 'avg', label: 'Average' }, { value: 'total', label: 'Total' }, { value: 'fixed', label: 'Fixed amount' }, { value: '', label: 'None' }]} w={130} /></Field>
            {edit.basis === 'fixed'
              ? <Field label="Amount ₹ Cr" stacked><TextIn value={String(edit.amount)} onChange={(x) => setEdit((e) => ({ ...e, amount: x }))} w={90} /></Field>
              : <Field label="% of value" stacked><TextIn value={String(edit.pct)} onChange={(x) => setEdit((e) => ({ ...e, pct: x }))} w={80} /></Field>}
            <Field label="Years" stacked><TextIn value={String(edit.years)} onChange={(x) => setEdit((e) => ({ ...e, years: x }))} w={60} /></Field>
            <Btn variant="primary" icon={Check} onClick={() => saveEdit(true)}>Save & approve</Btn>
            <Btn onClick={() => saveEdit(false)}>Save</Btn>
            <Btn onClick={() => setEdit(null)}>Cancel</Btn>
          </div>
        </div>
      )}
      {!rules.length ? <Empty icon={FileText} title={status === 'proposed' ? 'No proposed rules. Add training tenders and click Train.' : 'None.'} /> : (
        <table className="w-full" style={{ borderCollapse: 'collapse' }}>
          <thead><tr><th style={th}>Department</th><th style={th}>Work</th><th style={th}>Similar works</th><th style={th}>Turnover</th><th style={th}>Samples</th><th style={th} /></tr></thead>
          <tbody>
            {rules.map((r) => (
              <React.Fragment key={r.id}>
                <tr>
                  <td style={td}><div style={{ fontWeight: 500 }}>{r.dept_name || r.dept_key}</div>{r.dept_pattern && <div style={{ fontSize: 11, color: c.ink60 }}>also: {r.dept_pattern}</div>}{r.status === 'changed' && <div style={{ fontSize: 11, color: c.amber }}>Differs from the approved rule #{r.replaces_id}</div>}</td>
                  <td style={td}>{WT_LABEL[r.work_type] || r.work_type}</td>
                  <td style={td}><Mono>{tiersText(r)}</Mono></td>
                  <td style={td}><Mono>{turnoverText(r)}</Mono></td>
                  <td style={td}><button className="underline" style={{ color: c.indigo, fontSize: 12 }} onClick={() => showEvidence(r)}>{r.agree || 0} of {r.samples || 0} agree</button></td>
                  <td style={{ ...td, textAlign: 'right', whiteSpace: 'nowrap' }}>
                    {r.status !== 'approved' && <Btn size="sm" variant="primary" icon={Check} onClick={() => action(r, 'approve')}>Approve</Btn>}{' '}
                    <Btn size="sm" icon={Pencil} onClick={() => startEdit(r)}>Edit</Btn>{' '}
                    {r.status !== 'rejected' && <Btn size="sm" icon={X} onClick={() => action(r, 'reject')}>Reject</Btn>}{' '}
                    <Btn size="sm" icon={RotateCcw} onClick={() => action(r, 'relearn')}>Re-learn</Btn>
                  </td>
                </tr>
                {open === r.id && (
                  <tr><td colSpan={6} style={{ ...td, background: c.paper }}>
                    {!evidence ? 'Loading…' : !evidence.evidence.length ? 'No evidence (added by hand).' : evidence.evidence.map((ev) => (
                      <div key={ev.id} className="mb-2">
                        <div style={{ fontSize: 12 }}><b>Tender #{ev.tender_db_id || 'upload'}</b> · value {ev.value_cr ? `₹${ev.value_cr} Cr` : '—'} · {(ev.tiers || []).map((t) => `${t.count}×${t.pct}%`).join(' / ') || 'no similar-work rule'} · {ev.turnover?.basis ? turnoverText({ turnover: ev.turnover }) : 'no turnover rule'} · read by {ev.source_model}{ev.notes ? ` · note: ${ev.notes}` : ''}</div>
                        {(ev.criteria || []).filter((x) => /similar|turnover/i.test(`${x.metric} ${x.subject} ${x.requirement}`)).slice(0, 6).map((x, i) => (
                          <div key={i} style={{ fontSize: 11.5, color: c.ink60, paddingLeft: 10 }}>{x.ref} {x.requirement}</div>
                        ))}
                        {(ev.criteria_pages || []).length > 0 && <div style={{ fontSize: 11, color: c.ink40, paddingLeft: 10 }}>from {(ev.criteria_pages || []).map((p) => `${p.file} p${p.start_page}-${p.end_page}`).join('; ')}</div>}
                      </div>
                    ))}
                  </td></tr>
                )}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function ScreenerTraining({ call, toast, base, adminKey, workTypes }) {
  const [b, setB] = useState(null);
  const [items, setItems] = useState([]);
  const [q, setQ] = useState('');
  const [cands, setCands] = useState([]);
  const [notes, setNotes] = useState('');
  const [up, setUp] = useState({ dept_name: '', work_type: 'building', value_cr: '', notes: '', files: null });
  const [busy, setBusy] = useState('');
  const load = useCallback(async () => {
    try { const [bb, tt] = await Promise.all([call('/builder'), call('/training')]); setB(bb); setItems(tt.items || []); } catch (e) { toast(e.message); }
  }, [call, toast]);
  useEffect(() => { load(); }, [load]);
  const saveBuilder = async (patch) => { try { setB(await call('/builder', { method: 'PUT', body: patch })); } catch (e) { toast(e.message); } };
  const search = async () => { try { setCands((await call(`/training/candidates?q=${encodeURIComponent(q)}`)).items || []); } catch (e) { toast(e.message); } };
  const add = async (t, wt) => { try { await call('/training', { method: 'POST', body: { tender_db_id: t.id, work_type: wt || t.work_type, notes } }); toast('Added to training'); load(); } catch (e) { toast(e.message); } };
  const upload = async () => {
    if (!up.files?.length) { toast('Choose the documents to upload'); return; }
    setBusy('upload');
    try {
      const fd = new FormData();
      [...up.files].forEach((f) => fd.append('files', f));
      ['dept_name', 'work_type', 'value_cr', 'notes'].forEach((k) => fd.append(k, up[k]));
      const res = await fetch(`${String(base).replace(/\/+$/, '')}/admin/bid-agent/screener/training/upload`, { method: 'POST', headers: { 'x-admin-key': adminKey }, body: fd });
      if (!res.ok) throw new Error(`${res.status} ${(await res.text()).slice(0, 200)}`);
      toast('Documents uploaded'); setUp({ dept_name: '', work_type: up.work_type, value_cr: '', notes: '', files: null }); load();
    } catch (e) { toast(`Upload failed: ${e.message}`); } finally { setBusy(''); }
  };
  const patch = async (it, body) => { try { await call(`/training/${it.id}`, { method: 'PATCH', body }); load(); } catch (e) { toast(e.message); } };
  const th = { fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '6px 8px', borderBottom: `1px solid ${c.rule}` };
  const td = { fontSize: 12.5, padding: '6px 8px', borderBottom: `1px solid ${c.ruleSoft}`, verticalAlign: 'top' };
  const wtOpts = (workTypes || []).map((w) => ({ value: w, label: WT_LABEL[w] || w }));
  const tone = { read: c.seal, failed: c.stamp, reading: c.indigo, queued: c.amber };
  return (
    <>
      <Card style={{ marginBottom: 10 }}>
        <SubHead>Rulebook builder</SubHead>
        {!b ? 'Loading…' : (
          <div className="flex flex-wrap items-end gap-3">
            <FormSlot label="Builder"><Toggle checked={!!b.builder.enabled} onChange={(on) => saveBuilder({ enabled: on })} /><span style={{ fontSize: 12 }}>{b.builder.enabled ? 'On' : 'Off'}</span></FormSlot>
            <FormSlot label="Reader model (reads the criteria)"><Select value={b.builder.reader || ''} onChange={(x) => saveBuilder({ reader: x })} options={[{ value: '', label: 'Choose…' }, ...b.readers.map((r) => ({ value: r.name, label: r.label }))]} w={240} /></FormSlot>
            <FormSlot label="Monthly read limit"><TextIn value={String(b.builder.monthly_cap ?? 100)} onChange={(x) => setB((o) => ({ ...o, builder: { ...o.builder, monthly_cap: x } }))} w={90} />
              <Btn size="sm" onClick={() => saveBuilder({ monthly_cap: Number(b.builder.monthly_cap) || 0 })}>Save limit</Btn>
            </FormSlot>
            <FormSlot><RegisterRow label="Reads this month" value={String(b.reads_this_month)} /></FormSlot>
            <FormSlot><Btn variant="primary" icon={Play} onClick={async () => { await call('/builder/train', { method: 'POST' }); toast('Training starts within a minute'); }} disabled={!b.builder.enabled || !b.builder.reader}>Train</Btn></FormSlot>
          </div>
        )}
        {b && !b.builder.reader && <p className="mt-2" style={{ fontSize: 12, color: c.amber }}>Choose a reader model to start. Claude reads tender pages most accurately (paid); free providers read text only.</p>}
      </Card>

      <Card style={{ marginBottom: 10 }}>
        <SubHead>Add downloaded tenders</SubHead>
        <div className="flex flex-wrap items-end gap-2">
          <FormSlot label="Search (tender ID, title, department)"><TextIn value={q} onChange={setQ} w={300} /></FormSlot>
          <FormSlot label="Note for the reader (optional)"><TextIn value={notes} onChange={setNotes} w={300} placeholder="e.g. criteria in NIT clause 4" /><Btn icon={Search} onClick={search}>Search</Btn></FormSlot>
        </div>
        {cands.length > 0 && (
          <table className="w-full mt-2" style={{ borderCollapse: 'collapse' }}>
            <tbody>
              {cands.map((t) => (
                <tr key={t.id}>
                  <td style={td}><div style={{ fontWeight: 500 }}>{t.title}</div><Mono style={{ fontSize: 10.5, color: c.ink40 }}>{t.tender_id} · {t.dept_name}</Mono></td>
                  <td style={td}>{t.value_cr != null ? `₹${t.value_cr} Cr` : '—'}</td>
                  <td style={td}><Select value={t.work_type} onChange={(x) => setCands((cs) => cs.map((cc) => (cc.id === t.id ? { ...cc, work_type: x } : cc)))} options={wtOpts} w={140} /></td>
                  <td style={{ ...td, textAlign: 'right' }}><Btn size="sm" icon={Plus} onClick={() => add(t)}>Add to training</Btn></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card style={{ marginBottom: 10 }}>
        <SubHead>Upload documents of another tender</SubHead>
        <div className="flex flex-wrap items-end gap-2">
          <FormSlot label="Department (optional)"><TextIn value={up.dept_name} onChange={(x) => setUp((u) => ({ ...u, dept_name: x }))} w={240} placeholder="read from documents" /></FormSlot>
          <FormSlot label="Work type"><Select value={up.work_type} onChange={(x) => setUp((u) => ({ ...u, work_type: x }))} options={wtOpts} w={140} /></FormSlot>
          <FormSlot label="Tender value ₹ Cr (optional)"><TextIn value={up.value_cr} onChange={(x) => setUp((u) => ({ ...u, value_cr: x }))} w={170} placeholder="read from documents" /></FormSlot>
          <FormSlot label="Note (optional)"><TextIn value={up.notes} onChange={(x) => setUp((u) => ({ ...u, notes: x }))} w={220} /></FormSlot>
          <FormSlot label="Documents"><input type="file" multiple onChange={(e) => setUp((u) => ({ ...u, files: e.target.files }))} style={{ fontSize: 12 }} /><Btn icon={Upload} busy={busy === 'upload'} onClick={upload}>Upload</Btn></FormSlot>
        </div>
      </Card>

      <Card pad={false}>
        {!items.length ? <Empty icon={FileText} title="No training tenders yet." /> : (
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead><tr><th style={th}>Tender</th><th style={th}>Department</th><th style={th}>Work</th><th style={th}>Value</th><th style={th}>Note</th><th style={th}>Status</th><th style={th} /></tr></thead>
            <tbody>
              {items.map((it) => (
                <tr key={it.id}>
                  <td style={td}><div style={{ fontWeight: 500 }}>{it.title}</div><Mono style={{ fontSize: 10.5, color: c.ink40 }}>{it.tender_ref || 'upload'}</Mono></td>
                  <td style={td}>{it.dept_name || <span style={{ color: c.ink40 }}>{it.status === 'read' ? 'not found' : 'found on read'}</span>}</td>
                  <td style={td}><Select value={it.work_type} onChange={(x) => patch(it, { work_type: x })} options={wtOpts} w={130} /></td>
                  <td style={td}>{it.value_cr != null ? `₹${it.value_cr} Cr` : <span style={{ color: c.ink40 }}>{it.status === 'read' ? 'not found' : 'found on read'}</span>}</td>
                  <td style={{ ...td, fontSize: 11.5, color: c.ink60, maxWidth: 220 }}>{it.notes}</td>
                  <td style={td}><Mono style={{ color: tone[it.status] || c.ink }}>{it.status}</Mono>{it.error && <div style={{ fontSize: 11, color: c.stamp, maxWidth: 220 }}>{it.error}</div>}{it.source_model && <div style={{ fontSize: 10.5, color: c.ink40 }}>{it.source_model}</div>}</td>
                  <td style={{ ...td, textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <Btn size="sm" icon={RotateCcw} onClick={async () => { await call(`/training/${it.id}/reread`, { method: 'POST' }); load(); }}>Re-read</Btn>{' '}
                    <Btn size="sm" variant="danger" icon={Trash2} onClick={async () => { if (!window.confirm('Remove this training tender and its evidence?')) return; await call(`/training/${it.id}`, { method: 'DELETE' }); load(); }}>Remove</Btn>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <ScreenerLibrary call={call} toast={toast} />
    </>
  );
}

// Department library: a layout profile + a checked criteria example ("gold") per department, kept on the
// server. Training drafts them; once approved, any model (Claude, Gemini, Groq, Ollama…) reading that
// department's documents gets them as reference, so switching models needs no retraining.
function ScreenerLibrary({ call, toast }) {
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(null);
  const [edit, setEdit] = useState({ dept_name: '', profile: '' });
  const [showJson, setShowJson] = useState(false);
  const load = useCallback(async () => {
    try { setData(await call('/library')); } catch (e) { setData({ items: [], departments: [], missing: true }); }
  }, [call]);
  useEffect(() => { load(); }, [load]);
  const expand = (it) => {
    if (open === it.id) { setOpen(null); return; }
    setOpen(it.id); setShowJson(false); setEdit({ dept_name: it.dept_name || '', profile: it.profile || '' });
  };
  const save = async (it, quiet) => {
    try { await call(`/library/${it.id}`, { method: 'PUT', body: { dept_name: edit.dept_name, profile: edit.profile } }); if (!quiet) toast('Saved'); await load(); return true; } catch (e) { toast(e.message); return false; }
  };
  const approve = async (it) => {
    if (!(await save(it, true))) return;
    try { await call(`/library/${it.id}/approve`, { method: 'POST' }); toast('Approved: models now use it for this department'); load(); } catch (e) { toast(e.message); }
  };
  const remove = async (it) => {
    if (!window.confirm(`Delete the ${it.status} library entry for ${it.dept_name || it.dept_key}?`)) return;
    try { await call(`/library/${it.id}`, { method: 'DELETE' }); setOpen(null); load(); } catch (e) { toast(e.message); }
  };
  const th = { fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '6px 8px', borderBottom: `1px solid ${c.rule}` };
  const td = { fontSize: 12.5, padding: '6px 8px', borderBottom: `1px solid ${c.ruleSoft}`, verticalAlign: 'middle' };
  const srcLabel = { training: 'Training read', 'mac-import': 'Mac Tender QC', manual: 'Manual' };
  const items = data?.items || [];
  const goldRows = (g) => (Array.isArray(g?.criteria) ? g.criteria : null);
  return (
    <Card pad={false} style={{ marginTop: 10 }}>
      <div style={{ padding: '14px 16px 6px' }}>
        <SubHead>Department library</SubHead>
        <p style={{ fontSize: 12, color: c.ink60, marginTop: -4 }}>
          One profile (where the criteria are, the usual pattern) and one checked example per department. Training drafts them; after you approve, every AI model that reads this department's documents uses them as reference, so changing models needs no retraining.
        </p>
      </div>
      {!data ? <div style={{ padding: 16 }}>Loading…</div> : data.missing ? (
        <p style={{ padding: '0 16px 14px', fontSize: 12, color: c.amber }}>This server needs the latest update for the department library.</p>
      ) : !items.length ? <Empty icon={FileText} title="No department entries yet. Train on a tender, or import the Mac library." /> : (
        <table className="w-full" style={{ borderCollapse: 'collapse' }}>
          <thead><tr><th style={th}>Department</th><th style={th}>Status</th><th style={th}>Source</th><th style={th}>Updated</th><th style={th} /></tr></thead>
          <tbody>
            {items.map((it) => (
              <React.Fragment key={it.id}>
                <tr style={{ cursor: 'pointer' }} onClick={() => expand(it)}>
                  <td style={td}><div className="flex items-center gap-1.5">{open === it.id ? <ChevronDown size={14} /> : <ChevronRight size={14} />}<span style={{ fontWeight: 500 }}>{it.dept_name || it.dept_key}</span></div><Mono style={{ fontSize: 10.5, color: c.ink40, marginLeft: 20 }}>{it.dept_key}</Mono></td>
                  <td style={td}><Pill state={it.status === 'approved' ? 'ok' : 'warn'}>{it.status === 'approved' ? 'Approved' : 'Draft'}</Pill></td>
                  <td style={td}>{srcLabel[it.source] || it.source || '—'}{it.model ? <div style={{ fontSize: 10.5, color: c.ink40 }}>{it.model}</div> : null}</td>
                  <td style={td}>{it.updated_at ? fmtDateTime(it.updated_at * 1000, { seconds: false }) : '—'}</td>
                  <td style={{ ...td, textAlign: 'right' }}><Btn size="sm" onClick={(e) => { e?.stopPropagation?.(); expand(it); }}>{open === it.id ? 'Close' : 'Open'}</Btn></td>
                </tr>
                {open === it.id && (
                  <tr>
                    <td colSpan={5} style={{ ...td, background: c.paper, padding: '12px 16px' }}>
                      <div className="flex flex-wrap items-end gap-3" style={{ marginBottom: 10 }}>
                        <FormSlot label="Department (as on the portal)">
                          <input list={`lib-depts-${it.id}`} value={edit.dept_name} onChange={(e) => setEdit((o) => ({ ...o, dept_name: e.target.value }))} style={{ width: 340, fontFamily: mono, fontSize: 12.5, padding: '5px 8px', outline: 'none', color: c.ink, background: c.card, border: `1px solid ${c.rule}` }} />
                          <datalist id={`lib-depts-${it.id}`}>{(data.departments || []).map((d) => <option key={d.dept_key} value={d.dept_name} />)}</datalist>
                        </FormSlot>
                        <FormSlot>
                          <Btn size="sm" icon={Check} onClick={() => save(it)}>Save</Btn>
                          {it.status !== 'approved' && <Btn size="sm" variant="primary" icon={ShieldCheck} onClick={() => approve(it)}>Approve</Btn>}
                          <Btn size="sm" variant="danger" icon={Trash2} onClick={() => remove(it)}>Delete</Btn>
                        </FormSlot>
                      </div>
                      <p style={{ fontSize: 11.5, color: c.ink60, marginBottom: 8 }}>Match the department name to the one tenders show, so the entry is found (e.g. "CPWD" → "Central Public Works Department").</p>
                      <div style={{ fontSize: 13, fontWeight: 500, marginBottom: 4 }}>Profile</div>
                      <textarea value={edit.profile} onChange={(e) => setEdit((o) => ({ ...o, profile: e.target.value }))} rows={8} style={{ width: '100%', fontFamily: mono, fontSize: 12, padding: '6px 8px', border: `1px solid ${c.rule}`, background: c.card, color: c.ink, marginBottom: 10 }} />
                      <div className="flex items-center gap-2" style={{ marginBottom: 4 }}>
                        <span style={{ fontSize: 13, fontWeight: 500 }}>Gold example</span>
                        {it.gold?.tender && <Mono style={{ fontSize: 10.5, color: c.ink40 }}>{String(it.gold.tender)}</Mono>}
                        <Btn size="sm" onClick={() => setShowJson((v) => !v)}>{showJson ? 'Show list' : 'Show JSON'}</Btn>
                      </div>
                      {!it.gold ? <p style={{ fontSize: 12, color: c.ink60 }}>No example.</p> : (showJson || !goldRows(it.gold)) ? (
                        <pre style={{ fontFamily: mono, fontSize: 11, maxHeight: 320, overflow: 'auto', background: c.card, border: `1px solid ${c.rule}`, padding: 8, whiteSpace: 'pre-wrap' }}>{JSON.stringify(it.gold, null, 1)}</pre>
                      ) : (
                        <table className="w-full" style={{ borderCollapse: 'collapse', background: c.card }}>
                          <tbody>
                            {goldRows(it.gold).map((g, i) => (
                              <tr key={i}>
                                <td style={{ ...td, width: 60 }}><Mono>{g.ref}</Mono></td>
                                <td style={td}><div style={{ fontWeight: 500 }}>{g.subject}</div><div style={{ fontSize: 11.5, color: c.ink60 }}>{g.requirement}</div></td>
                                <td style={{ ...td, whiteSpace: 'nowrap' }}>{g.threshold_inr_cr ? `₹${g.threshold_inr_cr} Cr` : ''}{g.threshold_count ? ` × ${g.threshold_count}` : ''}{g.period_years ? ` · ${g.period_years} y` : ''}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </td>
                  </tr>
                )}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function ScreenerKeywords({ call, toast }) {
  const [kw, setKw] = useState(null);
  useEffect(() => { call('/keywords').then(mergeWtLabels).then((r) => setKw(Object.fromEntries((r.work_types || []).map((w) => [w, (r.keywords[w] || []).join(', ')])))).catch((e) => toast(e.message)); }, [call, toast]);
  if (!kw) return <Card>Loading…</Card>;
  const save = async () => {
    try { await call('/keywords', { method: 'PUT', body: { keywords: Object.fromEntries(Object.entries(kw).map(([k, v]) => [k, v.split(',').map((x) => x.trim()).filter(Boolean)])) } }); toast('Keywords saved; open tenders will be re-screened'); } catch (e) { toast(e.message); }
  };
  return (
    <Card>
      <p style={{ fontSize: 12, color: c.ink60, marginBottom: 8 }}>Titles are matched against these words first (in this order); unclear titles go to the AI providers. Comma separated.</p>
      {Object.keys(kw).map((w) => (
        <div key={w} className="flex items-start gap-2 mb-2">
          <span style={{ width: 120, fontSize: 12.5, paddingTop: 5 }}>{WT_LABEL[w] || w}</span>
          <textarea value={kw[w]} onChange={(e) => setKw((o) => ({ ...o, [w]: e.target.value }))} rows={2} style={{ flex: 1, fontFamily: mono, fontSize: 12, padding: '4px 6px', border: `1px solid ${c.rule}`, background: c.card, color: c.ink }} />
        </div>
      ))}
      <Btn variant="primary" icon={Check} onClick={save}>Save keywords</Btn>
    </Card>
  );
}

function ScreenerOrgCriteria({ call, toast, workTypes, onTypesChanged }) {
  const [data, setData] = useState(null);
  const [newType, setNewType] = useState('');
  const [typeBusy, setTypeBusy] = useState('');
  const [owner, setOwner] = useState('');
  const [form, setForm] = useState(null);
  const [saving, setSaving] = useState(false);
  const TURNOVER = [['avg_5y_cr', 'Average, 5 years'], ['avg_3y_cr', 'Average, 3 years'], ['total_5y_cr', 'Total, 5 years'], ['total_3y_cr', 'Total, 3 years']];
  const wts = (workTypes && workTypes.length ? workTypes : Object.keys(WT_LABEL)).filter((w) => w !== 'other');
  const formFor = (lim) => {
    const l = lim || {};
    return {
      turnover: Object.fromEntries(TURNOVER.map(([k]) => [k, l.turnover?.[k] ?? ''])),
      works: Object.fromEntries(wts.map((w) => [w, [0, 1, 2].map((i) => l.works?.[w]?.[i] ?? '')])),
      criteria: (l.criteria && l.criteria.length ? l.criteria : ['']).slice(),
    };
  };
  const load = useCallback((keep) => call('/orgs').then((r) => {
    setData(r);
    const first = keep || (r.owners || [])[0]?.owner_key || '';
    setOwner(first);
    setForm(formFor((r.limits || {})[first]));
  }).catch((e) => { toast(e.message); setData({ owners: [], limits: {} }); }), [call, toast]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [load]);
  if (!data || !form) return <Card>Loading…</Card>;
  const owners = data.owners || [];
  if (!owners.length) return <Card><Empty icon={Users} title="No organisations or users yet." /></Card>;
  const pick = (k) => { setOwner(k); setForm(formFor((data.limits || {})[k])); };
  const num = { width: 90, fontFamily: mono, fontSize: 12.5, padding: '4px 6px', border: `1px solid ${c.rule}`, background: c.card, color: c.ink, outline: 'none' };
  const setT = (k, v) => setForm((f) => ({ ...f, turnover: { ...f.turnover, [k]: v } }));
  const setW = (w, i, v) => setForm((f) => ({ ...f, works: { ...f.works, [w]: (f.works[w] || ['', '', '']).map((x, j) => (j === i ? v : x)) } }));
  // A new work type is registered on the server: its name becomes a keyword and the AI is told
  // about it, so listings can be sorted into it. Only added types can be removed again.
  const addType = async () => {
    const label = newType.trim();
    if (!label) return;
    setTypeBusy('add');
    try {
      mergeWtLabels(await call('/work-types', { method: 'POST', body: { label } }));
      setNewType('');
      toast(`"${label}" added; its name is now a keyword (edit more under Keywords) and open tenders will be re-screened`);
      if (onTypesChanged) await onTypesChanged();
    } catch (e) { toast(e.message); } finally { setTypeBusy(''); }
  };
  const removeType = async (w) => {
    if (!window.confirm(`Remove the work type "${WT_LABEL[w] || w}"? Its keywords go too, and tenders sorted into it are re-screened.`)) return;
    setTypeBusy(w);
    try {
      await call(`/work-types/${encodeURIComponent(w)}`, { method: 'DELETE' });
      setForm((f) => { const works = { ...f.works }; delete works[w]; return { ...f, works }; });
      toast('Work type removed');
      if (onTypesChanged) await onTypesChanged();
    } catch (e) { toast(e.message); } finally { setTypeBusy(''); }
  };
  const setC = (i, v) => setForm((f) => ({ ...f, criteria: f.criteria.map((x, j) => (j === i ? v : x)) }));
  const save = async () => {
    setSaving(true);
    try {
      const body = {
        ...((data.limits || {})[owner] || {}),
        turnover: form.turnover,
        works: Object.fromEntries(Object.entries(form.works).filter(([w]) => wts.includes(w)).map(([w, v]) => [w, v.filter((x) => x !== '')])),
        criteria: form.criteria.map((x) => x.trim()).filter(Boolean),
      };
      await call(`/orgs/${encodeURIComponent(owner)}/limits`, { method: 'PUT', body });
      toast('Saved; tenders will be re-screened');
      await load(owner);
    } catch (e) { toast(e.message); } finally { setSaving(false); }
  };
  const label = { fontSize: 12.5, color: c.ink };
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <span style={label}>Organisation</span>
        <Select w={280} value={owner} onChange={pick} options={owners.map((o) => ({ value: o.owner_key, label: o.kind === 'user' ? `${o.label} (individual)` : o.label }))} />
      </div>
      <SubHead>Turnover (₹ Cr)</SubHead>
      <div className="flex flex-wrap gap-4 mb-3">
        {TURNOVER.map(([k, l]) => (
          <label key={k} className="flex items-center gap-2"><span style={label}>{l}</span>
            <input type="number" min="0" step="any" value={form.turnover[k]} onChange={(e) => setT(k, e.target.value)} style={num} />
          </label>
        ))}
      </div>
      <SubHead>Largest completed works (₹ Cr)</SubHead>
      <table className="mb-3" style={{ borderCollapse: 'collapse' }}>
        <thead><tr>{['Work type', 'Largest', '2nd', '3rd', ''].map((h) => <th key={h || 'x'} style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '4px 8px 4px 0' }}>{h}</th>)}</tr></thead>
        <tbody>
          {wts.map((w) => (
            <tr key={w}>
              <td style={{ ...label, padding: '3px 12px 3px 0' }}>{WT_LABEL[w] || w}</td>
              {[0, 1, 2].map((i) => <td key={i} style={{ padding: '3px 8px 3px 0' }}><input type="number" min="0" step="any" value={form.works[w]?.[i] ?? ''} onChange={(e) => setW(w, i, e.target.value)} style={num} /></td>)}
              <td style={{ padding: '3px 0' }}>{!BUILTIN_WT.has(w) && <Btn size="sm" icon={X} busy={typeBusy === w} onClick={() => removeType(w)}>Remove</Btn>}</td>
            </tr>
          ))}
          <tr>
            <td colSpan={5} style={{ padding: '6px 0 0' }}>
              <div className="flex items-center gap-2">
                <input value={newType} maxLength={40} onChange={(e) => setNewType(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') addType(); }} placeholder="New work type, e.g. Tunnels"
                  style={{ width: 220, fontSize: 12.5, padding: '4px 8px', border: `1px solid ${c.rule}`, background: c.card, color: c.ink, outline: 'none' }} />
                <Btn size="sm" icon={Plus} busy={typeBusy === 'add'} disabled={!newType.trim()} onClick={addType}>Add work type</Btn>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <SubHead>Other qualification criteria</SubHead>
      {form.criteria.map((line, i) => (
        <div key={i} className="flex items-center gap-2 mb-2">
          <input value={line} maxLength={300} onChange={(e) => setC(i, e.target.value)} placeholder="e.g. Class AA registration with PWD Maharashtra"
            style={{ flex: 1, fontSize: 12.5, padding: '5px 8px', border: `1px solid ${c.rule}`, background: c.card, color: c.ink, outline: 'none' }} />
          {line.trim() && <Btn size="sm" icon={X} onClick={() => setForm((f) => ({ ...f, criteria: f.criteria.length > 1 ? f.criteria.filter((_, j) => j !== i) : [''] }))}>Remove</Btn>}
        </div>
      ))}
      <div className="flex flex-wrap gap-2 mt-2">
        <Btn size="sm" icon={Plus} disabled={form.criteria.length >= 30} onClick={() => setForm((f) => ({ ...f, criteria: [...f.criteria, ''] }))}>Add line</Btn>
        <Btn variant="primary" icon={Check} busy={saving} onClick={save}>Save criteria</Btn>
      </div>
    </Card>
  );
}

function ScreenerRecent({ call, onAsk }) {
  const [items, setItems] = useState(null);
  useEffect(() => { call('/recent?limit=50').then((r) => setItems(r.items || [])).catch(() => setItems([])); }, [call]);
  const th = { fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '6px 8px', borderBottom: `1px solid ${c.rule}` };
  const td = { fontSize: 12.5, padding: '6px 8px', borderBottom: `1px solid ${c.ruleSoft}`, verticalAlign: 'top' };
  if (!items) return <Card>Loading…</Card>;
  return (
    <Card pad={false}>
      {!items.length ? <Empty icon={Filter} title="Nothing screened yet." /> : (
        <table className="w-full" style={{ borderCollapse: 'collapse' }}>
          <thead><tr><th style={th}>Tender</th><th style={th}>Department</th><th style={th}>Value</th><th style={th}>Work type</th><th style={th}>Verdict</th><th style={th}>When</th>{onAsk && <th style={th} />}</tr></thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.tender_db_id}>
                <td style={td}><div>{i.title}</div><Mono style={{ fontSize: 10.5, color: c.ink40 }}>{i.tender_id}</Mono></td>
                <td style={td}>{i.dept_name}</td>
                <td style={td}>{i.value_cr != null ? `₹${i.value_cr} Cr` : '—'}</td>
                <td style={td}>{WT_LABEL[i.work_type] || i.work_type} <span style={{ fontSize: 10.5, color: c.ink40 }}>({i.source})</span></td>
                <td style={td}><Mono>{i.verdict || '—'}</Mono></td>
                <td style={td}>{ago(i.evaluated_at)}</td>
                {onAsk && <td style={{ ...td, textAlign: 'right' }}><Btn size="sm" icon={MessageSquare} onClick={() => onAsk(i.tender_db_id, i.tender_id)}>Ask the agent</Btn></td>}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

// AI providers for the Bid Agent. The server lists the ones it can run in config.providers
// (older servers: Claude only); the rest show as disabled.
const BID_AGENT_PROVIDERS = [
  { value: 'anthropic', label: 'Claude (Anthropic)', keyHint: 'sk-ant-…' },
  { value: 'gemini', label: 'Gemini (Google)', keyHint: 'AIza…' },
  { value: 'openai', label: 'ChatGPT (OpenAI)', keyHint: 'sk-…' },
];
// Used when the server can't list models live (no key yet, or an older server).
const BID_AGENT_FALLBACK_MODELS = {
  anthropic: ['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-fable-5-1'],
  gemini: ['gemini-2.5-pro', 'gemini-2.5-flash'],
  openai: ['gpt-5', 'gpt-5-mini'],
};
const MODEL_OTHER = '__other__';

// Model dropdown with an "Other…" escape to type a model id the list doesn't have.
function ModelPick({ value, onChange, models, placeholder, w = 220 }) {
  const [typing, setTyping] = useState(false);
  const ids = value && !models.includes(value) ? [value, ...models] : models;
  if (typing || !ids.length) {
    return (
      <span className="inline-flex items-center gap-1">
        <TextIn value={value} onChange={onChange} placeholder={placeholder} w={w - (ids.length ? 30 : 0)} />
        {ids.length > 0 && <Btn variant="ghost" size="sm" icon={ChevronDown} onClick={() => setTyping(false)} />}
      </span>
    );
  }
  const options = [
    ...(value ? [] : [{ value: '', label: placeholder ? `Default (${placeholder})` : 'Choose…' }]),
    ...ids.map((m) => ({ value: m, label: m })),
    { value: MODEL_OTHER, label: 'Other…' },
  ];
  return <Select value={value} options={options} w={w} onChange={(v) => (v === MODEL_OTHER ? setTyping(true) : onChange(v))} />;
}

// Bid Agent state for the Tender AI tab: config, employers, form templates, training, and
// the AI access form (provider, key, models).
function useBidAgent(base, adminKey, toast) {
  const [state, setState] = useState({ loading: true, missing: false, error: '', config: null, employers: [], forms: [] });
  const [keyIn, setKeyIn] = useState('');
  const [modelIn, setModelIn] = useState('');
  const [chatModelIn, setChatModelIn] = useState('');
  const [providerIn, setProviderIn] = useState('anthropic');
  const [models, setModels] = useState({ provider: '', list: [], source: '' });
  const [rulesIn, setRulesIn] = useState('');
  const [learned, setLearned] = useState([]);
  const [saving, setSaving] = useState(false);
  const [orgFilter, setOrgFilter] = useState('');
  const [busyOrg, setBusyOrg] = useState('');

  const load = useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: '' }));
    try {
      const [config, employers, forms] = await Promise.all([
        apiFetch(base, '/admin/bid-agent/config', { adminKey }),
        apiFetch(base, '/admin/bid-agent/employers', { adminKey }),
        apiFetch(base, '/admin/bid-agent/forms', { adminKey }),
      ]);
      setState({ loading: false, missing: false, error: '', config, employers: employers || [], forms: forms || [] });
      setModelIn(config?.model || '');
      setChatModelIn(config?.chat_model || '');
      setProviderIn(config?.provider || 'anthropic');
      // Training (newer servers only).
      const [rules, notes] = await Promise.all([
        apiFetch(base, '/admin/bid-agent/instructions', { adminKey }).catch(() => null),
        apiFetch(base, '/admin/bid-agent/learnings', { adminKey }).catch(() => null),
      ]);
      setRulesIn(rules?.text || '');
      setLearned(notes?.items || []);
    } catch (e) {
      const msg = String(e?.message || e);
      setState((s) => ({ ...s, loading: false, missing: /not found|404/i.test(msg), error: msg }));
    }
  }, [base, adminKey]);
  useEffect(() => { load(); }, [load]);

  // Models the provider offers for the saved (or just typed) key. Servers without the
  // models route, or without a key, fall back to the built-in list.
  const loadModels = useCallback(async (provider, apiKey = '') => {
    const fallback = BID_AGENT_FALLBACK_MODELS[provider] || [];
    try {
      const body = { provider };
      if (apiKey) body.api_key = apiKey;
      const r = await apiFetch(base, '/admin/bid-agent/models', { method: 'POST', adminKey, body });
      const list = (r?.models || []).map((m) => (typeof m === 'string' ? m : m.id)).filter(Boolean);
      setModels({ provider, list: list.length ? list : fallback, source: list.length ? 'live' : 'builtin' });
    } catch {
      setModels({ provider, list: fallback, source: 'builtin' });
    }
  }, [base, adminKey]);
  useEffect(() => { if (state.config) loadModels(providerIn); }, [state.config, providerIn, loadModels]);

  const save = async () => {
    setSaving(true);
    try {
      const body = { model: modelIn.trim(), chat_model: chatModelIn.trim() };
      if (state.config?.providers) body.provider = providerIn;
      if (keyIn.trim()) body.api_key = keyIn.trim();
      const config = await apiFetch(base, '/admin/bid-agent/config', { method: 'PUT', adminKey, body });
      setState((s) => ({ ...s, config }));
      setKeyIn('');
      toast('Agent settings saved');
    } catch (e) { toast(`Save failed: ${e.message}`); } finally { setSaving(false); }
  };
  const clearKey = async () => {
    setSaving(true);
    try {
      const body = { api_key: '' };
      if (state.config?.providers) body.provider = providerIn;
      const config = await apiFetch(base, '/admin/bid-agent/config', { method: 'PUT', adminKey, body });
      setState((s) => ({ ...s, config }));
      toast('API key removed');
    } catch (e) { toast(`Failed: ${e.message}`); } finally { setSaving(false); }
  };
  const saveRules = async () => {
    setSaving(true);
    try {
      const r = await apiFetch(base, '/admin/bid-agent/instructions', { method: 'PUT', adminKey, body: { text: rulesIn } });
      setRulesIn(r?.text || '');
      toast('Global instructions saved');
    } catch (e) { toast(`Save failed: ${e.message}`); } finally { setSaving(false); }
  };
  const forget = async (orgKey) => {
    if (!window.confirm('Forget this employer? Its learned section names and form templates are deleted; the next tender is read from scratch.')) return;
    setBusyOrg(orgKey);
    try {
      await apiFetch(base, `/admin/bid-agent/employers/${encodeURIComponent(orgKey)}`, { method: 'DELETE', adminKey });
      toast('Employer forgotten');
      load();
    } catch (e) { toast(`Failed: ${e.message}`); } finally { setBusyOrg(''); }
  };
  return {
    state, load, keyIn, setKeyIn, modelIn, setModelIn, chatModelIn, setChatModelIn, providerIn, setProviderIn,
    models, loadModels, rulesIn, setRulesIn, learned, saving, orgFilter, setOrgFilter, busyOrg, save, clearKey, saveRules, forget,
  };
}

function AgentMissing({ onRetry }) {
  return <Card><Empty icon={Sparkles} title="This server doesn't have the Bid Agent yet. Install it with bid_agent_server/install.py and deploy." action={<Btn icon={RefreshCw} onClick={onRetry}>Check again</Btn>} /></Card>;
}

// Heading for a block inside a Tender AI sub-tab.
function TaiHead({ title, note, right }) {
  return (
    <div className="flex items-end justify-between gap-3 mt-5 mb-2">
      <div className="flex items-baseline gap-3 min-w-0">
        <h3 style={{ fontFamily: cond, fontWeight: 700, fontSize: 16, color: c.ink }}>{title}</h3>
        {note && <span className="truncate" style={{ fontSize: 12, color: c.ink60 }}>{note}</span>}
      </div>
      {right}
    </div>
  );
}

function AgentAccessCard({ a }) {
  const { state, keyIn, setKeyIn, modelIn, setModelIn, chatModelIn, setChatModelIn, providerIn, setProviderIn, models, loadModels, saving, save, clearKey } = a;
  const cfg = state.config || {};
  const activeProvider = cfg.provider || 'anthropic';
  const supported = cfg.providers || ['anthropic'];
  const providerMeta = BID_AGENT_PROVIDERS.find((p) => p.value === providerIn) || BID_AGENT_PROVIDERS[0];
  const providerLabel = (v) => (BID_AGENT_PROVIDERS.find((p) => p.value === v) || { label: v }).label;
  // Key status for the provider in the dropdown (cfg.keys on multi-provider servers).
  const keyState = cfg.keys?.[providerIn]
    || (providerIn === activeProvider ? { set: cfg.api_key_set, hint: cfg.api_key_hint, source: cfg.api_key_source } : { set: false });
  const pickProvider = (v) => {
    setProviderIn(v);
    // Saved models belong to the active provider; another provider starts on its defaults.
    setModelIn(v === activeProvider ? (cfg.model || '') : '');
    setChatModelIn(v === activeProvider ? (cfg.chat_model || '') : '');
  };
  const fieldLabel = { fontSize: 13, color: c.ink, fontWeight: 500 };
  return (
    <Card>
      <SubHead>AI access</SubHead>
      <RegisterRow label="Provider" value={providerLabel(activeProvider)} />
      <RegisterRow label="API key" value={keyState.set ? `${keyState.hint || 'set'}${keyState.source === 'env' ? ' (from environment)' : ''}` : 'not set: keyword reading only'} tone={keyState.set ? c.seal : c.amber} />
      {providerIn === activeProvider && <RegisterRow label="Document model" value={cfg.model || cfg.default_model || '—'} />}
      {providerIn === activeProvider && cfg.default_chat_model && <RegisterRow label="Chat model" value={cfg.chat_model || cfg.default_chat_model} />}
      {/* Labels on row 1, controls on row 2: every control (inputs and buttons) is centred on the same line. */}
      <div className="mt-3 overflow-x-auto">
        <div style={{ display: 'grid', gridAutoFlow: 'column', gridTemplateRows: 'auto auto', justifyContent: 'start', alignItems: 'center', columnGap: 12, rowGap: 6 }}>
          <span style={fieldLabel}>Provider</span>
          <Select value={providerIn} w={180} onChange={pickProvider}
            options={BID_AGENT_PROVIDERS.map((p) => ({ value: p.value, label: supported.includes(p.value) ? p.label : `${p.label} (server update pending)`, disabled: !supported.includes(p.value) }))} />
          <span style={fieldLabel}>New API key</span>
          <TextIn type="password" value={keyIn} onChange={setKeyIn} placeholder={providerMeta.keyHint} w={240} />
          <span style={fieldLabel}>Document model (reads tenders){models.source === 'live' ? '' : ' · built-in list'}</span>
          <ModelPick key={`doc-${providerIn}`} value={modelIn} onChange={setModelIn} models={models.provider === providerIn ? models.list : []} placeholder={providerIn === activeProvider ? cfg.default_model : ''} />
          {cfg.default_chat_model && <span style={fieldLabel}>Chat model (answers)</span>}
          {cfg.default_chat_model && <ModelPick key={`chat-${providerIn}`} value={chatModelIn} onChange={setChatModelIn} models={models.provider === providerIn ? models.list : []} placeholder={providerIn === activeProvider ? cfg.default_chat_model : ''} />}
          <span />
          <div className="flex items-center gap-2">
            <Btn variant="primary" icon={Check} onClick={save} busy={saving}>Save</Btn>
            {keyState.source === 'settings' && <Btn variant="danger" icon={Trash2} onClick={clearKey} disabled={saving}>Remove key</Btn>}
            {keyIn.trim() && <Btn variant="ghost" icon={RefreshCw} onClick={() => loadModels(providerIn, keyIn.trim())}>List models for this key</Btn>}
          </div>
        </div>
      </div>
      <p className="mt-3" style={{ fontSize: 11.5, color: c.ink60 }}>The key is stored in app settings and never sent back to this console or to client apps.</p>
    </Card>
  );
}

function AgentTraining({ a }) {
  const { rulesIn, setRulesIn, learned, saving, saveRules } = a;
  const th = { fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '6px 8px', borderBottom: `1px solid ${c.rule}` };
  const td = { fontSize: 12.5, padding: '6px 8px', borderBottom: `1px solid ${c.ruleSoft}`, verticalAlign: 'top' };
  return (
    <>
      <Card>
        <SubHead>Global instructions</SubHead>
        <p style={{ fontSize: 11.5, color: c.ink60, marginBottom: 6 }}>Apply to every organisation, before their own instructions. Keep them short.</p>
        <textarea value={rulesIn} onChange={(e) => setRulesIn(e.target.value)} rows={5} placeholder="One instruction per line"
          style={{ width: '100%', fontFamily: mono, fontSize: 12.5, padding: '6px 8px', color: c.ink, background: c.card, border: `1px solid ${c.rule}`, outline: 'none' }} />
        <div className="mt-2"><Btn variant="primary" icon={Check} onClick={saveRules} busy={saving}>Save instructions</Btn></div>
      </Card>
      <Card pad={false} style={{ marginTop: 12 }}>
        {!learned.length ? <Empty icon={Sparkles} title="Nothing learned yet. Users teach the agent by saying “remember …” in a chat." /> : (
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead><tr><th style={th}>Learned</th><th style={th}>Owner</th><th style={th}>Employer</th><th style={th}>State</th></tr></thead>
            <tbody>
              {learned.map((l) => (
                <tr key={l.id}>
                  <td style={td}>{l.text}</td>
                  <td style={td}><Mono>{l.owner}</Mono></td>
                  <td style={{ ...td, color: c.ink60 }}>{l.employer_key || 'all'}</td>
                  <td style={td}><Mono style={{ color: l.active ? c.seal : c.ink40 }}>{l.active ? 'active' : 'paused'}</Mono></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function AgentEmployersForms({ a }) {
  const { state, orgFilter, setOrgFilter, busyOrg, forget } = a;
  const forms = orgFilter ? state.forms.filter((f) => f.org_key === orgFilter) : state.forms;
  const th = { fontFamily: mono, fontSize: 10.5, letterSpacing: '0.09em', color: c.ink60, textTransform: 'uppercase', textAlign: 'left', padding: '6px 8px', borderBottom: `1px solid ${c.rule}` };
  const td = { fontSize: 12.5, padding: '6px 8px', borderBottom: `1px solid ${c.ruleSoft}`, verticalAlign: 'top' };
  return (
    <>
      <TaiHead title="Employers learned" note="Section names and form codes remembered per tendering authority" />
      <Card pad={false}>
        {!state.employers.length ? <Empty icon={Sparkles} title="None yet. Employers appear after their first bid pack." /> : (
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead><tr><th style={th}>Employer</th><th style={th}>Tenders</th><th style={th}>Section names</th><th style={th}>Forms</th><th style={th} /></tr></thead>
            <tbody>
              {state.employers.map((o) => (
                <tr key={o.org_key}>
                  <td style={td}><div style={{ fontWeight: 500 }}>{o.org_name || o.org_key}</div><Mono style={{ fontSize: 10.5, color: c.ink40 }}>{o.org_key}</Mono></td>
                  <td style={td}><Mono>{o.tender_count}</Mono></td>
                  <td style={{ ...td, fontSize: 11.5, color: c.ink60 }}>
                    {Object.entries(o.aliases || {}).filter(([, v]) => v.length).map(([role, v]) => (
                      <div key={role}><Mono style={{ color: c.indigo }}>{role}</Mono>: {v.join(' · ')}</div>
                    ))}
                  </td>
                  <td style={td}>
                    <button className="underline" style={{ fontSize: 12, color: c.indigo }} onClick={() => setOrgFilter(o.org_key)}>{(o.form_codes || []).length} forms</button>
                  </td>
                  <td style={{ ...td, textAlign: 'right' }}><Btn size="sm" variant="danger" icon={Trash2} busy={busyOrg === o.org_key} onClick={() => forget(o.org_key)}>Forget</Btn></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <TaiHead title="Form templates" note="Bidding forms converted once and reused while the employer's wording doesn't change"
        right={<Select value={orgFilter} onChange={setOrgFilter} w={240} options={[{ value: '', label: 'All employers' }, ...state.employers.map((o) => ({ value: o.org_key, label: o.org_name || o.org_key }))]} />} />
      <Card pad={false}>
        {!forms.length ? <Empty icon={FileText} title="No form templates yet." /> : (
          <table className="w-full" style={{ borderCollapse: 'collapse' }}>
            <thead><tr><th style={th}>Form</th><th style={th}>Title</th><th style={th}>Employer</th><th style={th}>Used</th><th style={th}>From file</th></tr></thead>
            <tbody>
              {forms.map((f, i) => (
                <tr key={`${f.org_key}-${f.form_code}-${i}`}>
                  <td style={td}><Mono>{f.form_code}</Mono></td>
                  <td style={td}>{f.title}</td>
                  <td style={{ ...td, color: c.ink60 }}>{f.org_key}</td>
                  <td style={td}><Mono>{f.use_count}×</Mono></td>
                  <td style={{ ...td, fontSize: 11.5, color: c.ink60 }}>{f.source_file}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

const TAI_TABS = [['overview', 'Overview'], ['providers', 'AI providers'], ['training', 'Training'], ['foryou', 'Tenders for you'], ['employers', 'Employers & forms'], ['ask', 'Try the agent']];

/* Tender AI: the Bid Agent and the Tender Screener as one feature. The screener picks
   "Tenders for you"; the agent reads those tenders, prepares bid packs and answers chats. */
function TenderAIPanel({ toast, base, adminKey }) {
  const [tab, setTab] = useState('overview');
  const [askId, setAskId] = useState(0);
  const [askRef, setAskRef] = useState('');
  const a = useBidAgent(base, adminKey, toast);
  const s = useScreener(base, adminKey, toast, tab === 'overview');
  const cfg = a.state.config || {};
  // Updated servers run the agent on the screener's model list (one AI setup).
  const listAI = cfg.ai_source === 'list';
  const sc = s.cfg;
  const today = s.stats?.today || {};
  const v = today.verdicts || {};

  // Each half degrades on its own: a server without one of them still shows the other.
  const agentGate = (node) => (a.state.missing ? <AgentMissing onRetry={a.load} />
    : !a.state.config ? <Card><Empty icon={Loader2} title={a.state.error || 'Loading…'} /></Card> : node);
  const screenerGate = (node) => (s.missing ? <ScreenerMissing onRetry={s.load} />
    : !sc ? <Card><Empty icon={Loader2} title={s.err || 'Loading…'} /></Card> : node);
  const askAgent = (id, ref = '') => { setAskId(Number(id) || 0); setAskRef(ref || ''); setTab('ask'); };
  const screenerValue = sc ? (sc.enabled ? (sc.online ? 'Running' : 'No contact') : 'Off') : s.missing ? 'Not installed' : '—';
  const screenerTone = sc?.enabled && sc?.online ? c.seal : c.amber;

  return (
    <Panel code="TAI" title="Tender AI" note="Screens tenders for each user, then reads them and prepares bid packs"
      right={<Btn icon={RefreshCw} size="sm" onClick={() => { a.load(); s.load(); }} busy={a.state.loading}>Refresh</Btn>}>
      {a.state.error && !a.state.missing && a.state.config && <Card style={{ marginBottom: 10 }}><span style={{ color: c.stamp, fontSize: 12.5 }}>{a.state.error}</span></Card>}
      {s.err && !s.missing && sc && <Card style={{ marginBottom: 10 }}><span style={{ color: c.stamp, fontSize: 12.5 }}>{s.err}</span></Card>}
      <StatStrip items={[
        ['AI reading', a.state.config ? (cfg.api_key_set ? 'On' : 'Off') : '—', cfg.api_key_set ? c.seal : c.amber],
        ['Screener', screenerValue, screenerTone],
        ['Screened today', today.tenders || 0, c.ink],
        ['Eligible', v.eligible || 0, c.seal],
        ['Borderline', v.borderline || 0, c.amber],
        ['Employers learned', a.state.employers.length, c.ink],
      ]} note={sc ? `Screener last contact ${ago(sc.heartbeat?.at)}` : undefined} />
      <div className="flex flex-wrap gap-1 mb-3">
        {TAI_TABS.map(([k, label]) => (
          <button key={k} onClick={() => setTab(k)} style={{ fontFamily: mono, fontSize: 11.5, padding: '4px 10px', border: `1px solid ${tab === k ? c.indigo : c.rule}`, background: tab === k ? c.indigoSoft : c.card, color: tab === k ? c.indigo : c.ink60 }}>{label}</button>
        ))}
      </div>

      {tab === 'overview' && (
        <>
          {agentGate(
            <Card>
              <SubHead>Agent</SubHead>
              {listAI ? (
                <RegisterRow label="AI" value={cfg.ai_first ? `${cfg.ai_first.label || cfg.ai_first.name} · ${cfg.ai_first.model}` : 'no model on: keyword reading only'} tone={cfg.ai_first ? c.seal : c.amber} />
              ) : (
                <>
                  <RegisterRow label="Provider" value={(BID_AGENT_PROVIDERS.find((p) => p.value === (cfg.provider || 'anthropic')) || {}).label || cfg.provider} />
                  <RegisterRow label="API key" value={cfg.api_key_set ? (cfg.api_key_hint || 'set') : 'not set: keyword reading only'} tone={cfg.api_key_set ? c.seal : c.amber} />
                  <RegisterRow label="Document model" value={cfg.model || cfg.default_model || '—'} />
                  {cfg.default_chat_model && <RegisterRow label="Chat model" value={cfg.chat_model || cfg.default_chat_model} />}
                </>
              )}
              <RegisterRow label="Form templates" value={`${a.state.forms.length} (${a.state.forms.reduce((n, f) => n + Math.max(0, (f.use_count || 1) - 1), 0)} reuses)`} />
            </Card>,
          )}
          <div style={{ height: 12 }} />
          {screenerGate(<ScreenerStatus s={s} toast={toast} />)}
        </>
      )}

      {tab === 'providers' && (
        <>
          <TaiHead title="AI models" note="One list for the agent and the screener" />
          {screenerGate(<ScreenerProviders cfg={sc} setCfg={s.setCfg} call={s.call} toast={toast} />)}
          {/* Older servers: the agent still has its own AI settings until it reads the list above. */}
          {a.state.config && !listAI && (
            <>
              <TaiHead title="Agent model (until the server update)" note="The agent switches to the list above once the server is updated" />
              <AgentAccessCard a={a} />
            </>
          )}
          {a.state.missing && <AgentMissing onRetry={a.load} />}
        </>
      )}

      {tab === 'training' && (
        <>
          <TaiHead title="Agent instructions" note="Every chat follows these; users teach the agent by saying “remember …”" />
          {agentGate(cfg.default_chat_model ? <AgentTraining a={a} /> : <Card><Empty icon={Sparkles} title="This server's Bid Agent has no training yet. Update and deploy the server." /></Card>)}
          <TaiHead title="Screening rulebook" note="Eligibility rules learned from the training set; approve, edit or reject" />
          {screenerGate(<ScreenerRulebook call={s.call} toast={toast} workTypes={sc?.work_types} />)}
          <TaiHead title="Training set" note="Tenders the rulebook is built from" />
          {screenerGate(<ScreenerTraining call={s.call} toast={toast} base={base} adminKey={adminKey} workTypes={sc?.work_types} />)}
          <TaiHead title="Work-type keywords" note="Used when no AI model answers" />
          {screenerGate(<ScreenerKeywords call={s.call} toast={toast} />)}
        </>
      )}

      {tab === 'foryou' && (
        <>
          <TaiHead title="Qualification criteria" note="Per organisation; the screener and the agent use these" />
          {screenerGate(<ScreenerOrgCriteria call={s.call} toast={toast} workTypes={sc?.work_types} onTypesChanged={s.load} />)}
          <TaiHead title="Tenders for you" note="Latest screening verdicts; ask the agent about any of them" />
          {screenerGate(<ScreenerRecent call={s.call} onAsk={a.state.config?.default_chat_model ? askAgent : undefined} />)}
        </>
      )}

      {tab === 'employers' && agentGate(<AgentEmployersForms a={a} />)}

      {tab === 'ask' && agentGate(cfg.default_chat_model
        ? <BidAgentConsoleChat base={base} adminKey={adminKey} toast={toast} initialTenderId={askId} initialTenderRef={askRef} bare />
        : <Card><Empty icon={Sparkles} title="This server's Bid Agent has no chat yet. Update and deploy the server." /></Card>)}
    </Panel>
  );
}

const NAV = [
  { code: 'SRV', key: 'server',  label: 'Server',   icon: Server },
  { code: 'CFG', key: 'config',  label: 'Settings', icon: Sliders },
  { code: 'SCR', key: 'scraper', label: 'Scraper',  icon: Globe },
  { code: 'ARC', key: 'archive', label: 'Archive',  icon: Archive },
  { code: 'JOB', key: 'jobs',    label: 'Jobs',     icon: Layers },
  { code: 'CAP', key: 'captcha', label: 'Captchas', icon: Eye, badge: true },
  { code: 'USR', key: 'users',   label: 'Users',    icon: Users },
  { code: 'TAI', key: 'tenderai', label: 'Tender AI', icon: Sparkles },
  { code: 'FS',  key: 'storage', label: 'Files',    icon: Folder },
  { code: 'LOG', key: 'logs',    label: 'Logs',     icon: Terminal },
  { code: 'DB',  key: 'db',      label: 'Database', icon: Database },
];

const CONNECTION_PROFILE_KEY = 'bidmanager.admin.profile.v1';
const CONNECTION_LAST_GOOD_KEY = 'bidmanager.admin.connection-last-good.v1';
function loadConnectionProfile() {
  try {
    const raw = localStorage.getItem(CONNECTION_PROFILE_KEY);
    const profile = raw ? JSON.parse(raw) : null;
    if (LEGACY_PRODUCTION_API_BASES.includes(profile?.bases?.prod)) {
      profile.bases.prod = PRODUCTION_API_BASE;
    }
    // Remove obsolete placeholder buckets from profiles saved by older UI builds.
    if (profile?.storageUrls?.prod === 'gs://rakshit-bidmanager-docs') {
      profile.storageUrls.prod = PRODUCTION_STORAGE_ROOT;
    }
    if (profile?.storageUrls?.staging === 'gs://rakshit-bidmanager-docs-stg') {
      profile.storageUrls.staging = '';
    }
    if (profile) localStorage.setItem(CONNECTION_PROFILE_KEY, JSON.stringify(profile));
    return profile;
  } catch {
    return null;
  }
}

export default function BidManagerControl() {
  const savedProfile = useMemo(loadConnectionProfile, []);
  const [tab, setTab] = useState('server');
  const [env, setEnv] = useState(savedProfile?.env || 'prod');
  // WIRE: persist all three of these (e.g. localStorage or Electron's config store) so they survive a restart
  const [bases, setBases] = useState(() => ({
    ...Object.fromEntries(Object.entries(ENVS).map(([k, v]) => [k, v.base])),
    ...(savedProfile?.bases || {}),
    ...(DESKTOP_LOCAL_API_BASE ? { local: DESKTOP_LOCAL_API_BASE } : {}),
  }));
  const setBase = useCallback((url) => setBases((b) => ({ ...b, [env]: url })), [env]);

  const [dbUrls, setDbUrls] = useState({
    prod: 'postgresql://bm_app@10.42.0.5:5432/bidmanager',
    staging: 'postgresql://bm_app@10.42.0.6:5432/bidmanager_staging',
    local: 'postgresql://127.0.0.1:5432/bidmanager',
    ...(savedProfile?.dbUrls || {}),
  });
  const setDbUrl = useCallback((url) => setDbUrls((d) => ({ ...d, [env]: url })), [env]);

  const [storageUrls, setStorageUrls] = useState({
    prod: PRODUCTION_STORAGE_ROOT,
    staging: '',
    local: '~/BidManagerData/files',
    ...(savedProfile?.storageUrls || {}),
  });
  const setStorageUrl = useCallback((url) => setStorageUrls((s) => ({ ...s, [env]: url })), [env]);

  const [keyVal, setKeyVal] = useState(savedProfile?.keyVal || '');
  const [showKey, setShowKey] = useState(false);
  const [toastMsg, setToastMsg] = useState(null);
  const [clock, setClock] = useState(new Date());
  const [connectionState, setConnectionState] = useState('checking');
  const [captchas, setCaptchas] = useState([]);
  // Local-only preset: which values the three fields above default to when env === 'local'.
  // 'cloud' = server runs here, DB + files stay on the shared cloud instances · 'local' = both also run on this machine
  const [localScope, setLocalScope] = useState(savedProfile?.localScope || 'cloud');

  useEffect(() => { const t = setInterval(() => setClock(new Date()), 1000); return () => clearInterval(t); }, []);
  useEffect(() => {
    let cancelled = false;
    let timer = null;
    const api = createApi(bases[env], keyVal);
    setConnectionState('checking');

    const checkConnection = async () => {
      try {
        const health = await api.health();
        if (!cancelled) setConnectionState(health.status === 'serving' ? 'connected' : 'disconnected');
      } catch {
        if (!cancelled) setConnectionState('disconnected');
      } finally {
        if (!cancelled) timer = setTimeout(checkConnection, 15000);
      }
    };

    checkConnection();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [bases, env, keyVal]);
  // Persists the connection profile (env, base URLs, admin key) so it survives a restart.
  useEffect(() => {
    try {
      localStorage.setItem(CONNECTION_PROFILE_KEY, JSON.stringify({ env, bases, dbUrls, storageUrls, keyVal, localScope }));
    } catch {}
  }, [env, bases, dbUrls, storageUrls, keyVal, localScope]);
  // WIRE: swap for SSE — these expire in under three minutes, polling loses time.
  // No SSE endpoint exists for captchas yet, so this polls fairly often instead.
  useEffect(() => {
    let cancelled = false;
    const api = createApi(bases[env], keyVal);
    const poll = () => api.captchaQueue().then((q) => { if (!cancelled) setCaptchas(q); }).catch(() => {});
    poll();
    const t = setInterval(poll, 8000);
    return () => { cancelled = true; clearInterval(t); };
  }, [bases, env, keyVal]);
  const toast = useCallback((m) => { setToastMsg(m); setTimeout(() => setToastMsg(null), 2600); }, []);

  const Body = { server: ServerPanel, config: ConfigPanel, scraper: ScraperPanel, archive: ArchivePanel, jobs: JobsPanel, captcha: CaptchaPanel, users: UsersPanel, tenderai: TenderAIPanel, storage: StoragePanel, logs: LogsPanel, db: DbPanel }[tab];

  return (
    <div style={{ background: c.paper, minHeight: '100vh', fontFamily: sans, color: c.ink }}>
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Sans+Condensed:wght@600;700&display=swap');
        * { box-sizing: border-box; }
        button:focus-visible, input:focus-visible, select:focus-visible, a:focus-visible {
          outline: 2px solid ${c.indigo}; outline-offset: 1px;
        }
        input[type=number]::-webkit-outer-spin-button, input[type=number]::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }
        input[type=number] { -moz-appearance: textfield; }
        .bm-console::-webkit-scrollbar { width: 10px; }
        .bm-console::-webkit-scrollbar-track { background: ${c.console}; }
        .bm-console::-webkit-scrollbar-thumb { background: ${c.consoleRule}; }
        .bm-line { animation: bmIn 240ms ease-out; }
        @keyframes bmIn { from { opacity: 0; } to { opacity: 1; } }
        main table tbody tr > td { transition: background 120ms ease-out; }
        main table tbody tr:hover > td { background: ${c.paper}; }
        @media (prefers-reduced-motion: reduce) {
          *, *::before, *::after { animation-duration: 0.001ms !important; transition-duration: 0.001ms !important; }
        }
      `}</style>

      {/* Masthead */}
      <header className="sticky top-0 z-20" style={{ background: c.card, borderBottom: `1px solid ${c.rule}` }}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2 mx-auto" style={{ maxWidth: 1400 }}>
          <div className="flex items-center gap-2.5">
            <img src={bmServerIcon} alt="" width={26} height={26} style={{ borderRadius: 6, display: 'block' }} />
            <span style={{ fontFamily: cond, fontWeight: 700, fontSize: 18, letterSpacing: '-0.01em', color: c.ink }}>BidManager</span>
            <span style={{ fontFamily: mono, fontSize: 10.5, letterSpacing: '0.18em', textTransform: 'uppercase', color: c.indigo }}>Control</span>
          </div>

          <span className="hidden md:block" style={{ width: 1, height: 20, background: c.rule }} />

          <div className="flex items-center gap-2">
            <Select value={env} onChange={setEnv} w={132}
              options={Object.entries(ENVS).map(([k, v]) => ({ value: k, label: v.label }))} />
            <button onClick={() => setTab('config')} title="Change in Settings → Connection"
              className="hidden lg:inline-block truncate" style={{ cursor: 'pointer', background: 'none', border: 'none', padding: 0 }}>
              <Mono style={{ fontSize: 11.5, color: c.ink40, maxWidth: 280 }}>{bases[env] || '— not set —'}</Mono>
            </button>
            <button onClick={() => toast('Endpoint copied')} style={{ color: c.ink40, cursor: 'pointer' }} aria-label="Copy endpoint"><Copy size={12} /></button>
          </div>

          <span className="flex-1" />

          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1.5 px-2" style={{ border: `1px solid ${c.rule}`, background: c.paper }}>
              <Key size={12} style={{ color: c.ink40 }} />
              <input
                type={showKey ? 'text' : 'password'} value={keyVal} onChange={(e) => setKeyVal(e.target.value)}
                placeholder="Admin key" aria-label="Admin key"
                style={{ fontFamily: mono, fontSize: 11.5, padding: '5px 0', width: 118, border: 'none', outline: 'none', background: 'transparent', color: c.ink }} />
              <button onClick={() => setShowKey(!showKey)} style={{ color: c.ink40, fontFamily: mono, fontSize: 10, cursor: 'pointer' }}>
                {showKey ? 'hide' : 'show'}
              </button>
            </span>
            <Pill state={connectionState === 'connected' ? 'ok' : connectionState === 'disconnected' ? 'error' : 'neutral'}>
              {connectionState}
            </Pill>
            <Mono className="hidden sm:inline" style={{ fontSize: 11.5, color: c.ink60 }}>
              {clock.toLocaleTimeString('en-GB', { hour12: false })} IST
            </Mono>
          </div>
        </div>
        {captchas.length > 0 && tab !== 'captcha' && (
          <button onClick={() => setTab('captcha')}
            className="flex items-center gap-2 w-full px-4 py-2 text-left"
            style={{ background: c.stampSoft, borderTop: `1px solid #E3B7B1`, cursor: 'pointer' }}>
            <Bell size={13} style={{ color: c.stamp }} />
            <span style={{ fontSize: 12.5, color: c.stamp }}>
              {captchas.length} captcha{captchas.length === 1 ? '' : 's'} waiting on you — sessions are held open until you answer
            </span>
            <span className="flex-1" />
            <span style={{ fontFamily: mono, fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', color: c.stamp, borderBottom: `1px solid ${c.stamp}` }}>Solve now</span>
          </button>
        )}
      </header>

      <div className="flex flex-col">
        {/* Register rail — always a horizontal top bar, not a responsive sidebar */}
        <nav className="shrink-0 flex overflow-x-auto"
          style={{ background: c.card, borderBottom: `1px solid ${c.rule}`, width: undefined, minWidth: 0 }}>
          <div className="flex">
            {NAV.map((n) => {
              const on = tab === n.key;
              return (
                <button key={n.key} onClick={() => setTab(n.key)}
                  className="flex items-center gap-2 px-3 py-2 whitespace-nowrap transition-colors"
                  style={{
                    background: on ? c.paper : 'transparent',
                    borderLeft: `2px solid ${on ? c.indigo : 'transparent'}`,
                    color: on ? c.ink : c.ink60, cursor: 'pointer', textAlign: 'left',
                  }}>
                  <n.icon size={14} style={{ color: on ? c.indigo : c.ink40 }} />
                  <span style={{ fontSize: 13, fontWeight: on ? 600 : 400 }}>{n.label}</span>
                  {n.badge && captchas.length > 0 && (
                    <span style={{
                      fontFamily: mono, fontSize: 10, color: '#fff', background: c.stamp,
                      padding: '1px 5px', lineHeight: 1.5,
                    }}>{captchas.length}</span>
                  )}
                </button>
              );
            })}
          </div>
        </nav>

        <main className="flex-1 min-w-0 w-full mx-auto p-4 md:p-5 xl:p-6" style={{ maxWidth: 1400 }}>
          <Body
            toast={toast} captchas={captchas} setCaptchas={setCaptchas}
            env={env} base={bases[env]} adminKey={keyVal} setBase={setBase}
            dbUrl={dbUrls[env]} setDbUrl={setDbUrl}
            storageUrl={storageUrls[env]} setStorageUrl={setStorageUrl}
            localScope={localScope} setLocalScope={setLocalScope}
          />
        </main>
      </div>

      {toastMsg && (
        <div className="fixed bottom-5 left-1/2 z-30 flex items-center gap-2 px-3.5 py-2"
          style={{ transform: 'translateX(-50%)', background: c.ink, color: '#fff', border: `1px solid ${c.ink}` }}>
          <Check size={13} />
          <span style={{ fontSize: 12.5 }}>{toastMsg}</span>
        </div>
      )}
    </div>
  );
}
