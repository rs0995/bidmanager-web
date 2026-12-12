import { __resetKV, writeJSON } from '../src/lib/kv';
import {
  isStatusPending,
  rehydrateTenderStatus,
  requestStatusCheck,
  resumeStatusChecks,
  STATUS_COOLDOWN_MS,
  statusGate,
  type StatusResult,
} from '../src/lib/tenderStatus';
import { getAlerts, rehydrateAlerts } from '../src/lib/alerts';
import { statusMessage } from '../src/data/docs';
import { toTender } from '../src/lib/serverTender';
import { api, type ServerTender } from '../src/lib/api';
import { queryClient } from '../src/lib/queryClient';

// "Check status" for a closed / archived tender: the server reads the portal's Tender
// Stage (POST /client/tenders/{id}/fetch-status), polled like a download job.

jest.mock('../src/lib/api', () => ({
  api: {
    fetchTenderStatus: jest.fn(async () => ({ job_id: 'job-1' })),
    downloadStatus: jest.fn(),
    tender: jest.fn(),
    tenderDocuments: jest.fn(async () => ({ items: [] })),
  },
}));

const mocked = api as jest.Mocked<typeof api>;

const tender = (over: Partial<ServerTender> = {}) =>
  ({
    id: 7,
    tender_id: '2026_pwd_7_1',
    title: 'Road works',
    status: 'Technical Bid Opening',
    last_status_checked_at: 100,
    ...over,
  } as ServerTender);

const settle = () =>
  new Promise<StatusResult>(resolve => {
    requestStatusCheck(tender(), resolve);
  });

beforeEach(() => {
  __resetKV();
  rehydrateTenderStatus();
  rehydrateAlerts();
  jest.clearAllMocks();
});

// The shared query cache keeps garbage-collection timers; drop them so Jest can exit.
afterAll(() => queryClient.clear());

describe('status check', () => {
  it('reports a changed status, adds an alert and lists result files', async () => {
    mocked.downloadStatus.mockResolvedValueOnce({ status: 'completed' });
    mocked.tender.mockResolvedValueOnce(
      tender({ status: 'AOC', last_status_checked_at: 200 }),
    );
    mocked.tenderDocuments.mockResolvedValueOnce({
      items: [{ id: 1 }, { id: 2 }],
    } as never);
    const r = await settle();
    expect(mocked.fetchTenderStatus).toHaveBeenCalledWith(7);
    expect(r).toMatchObject({ ok: true, status: 'AOC', statusChanged: true });
    expect(statusMessage(r as never)).toBe(
      'Status updated: AOC · 2 result files',
    );
    expect(getAlerts()[0].message).toBe('Status of “Road works”: AOC.');
    expect(isStatusPending('2026_PWD_7_1')).toBe(false);
  });

  it('counts a failed job as done when the status was still saved', async () => {
    mocked.downloadStatus.mockResolvedValueOnce({
      status: 'failed',
      error: 'no result files',
    });
    mocked.tender.mockResolvedValueOnce(
      tender({ last_status_checked_at: 300 }),
    );
    const r = await settle();
    expect(r).toMatchObject({ ok: true, statusChanged: false });
    expect(statusMessage(r as never)).toBe(
      'Status unchanged: Technical Bid Opening',
    );
    expect(getAlerts()).toHaveLength(0);
  });

  it('reports the error when nothing was saved', async () => {
    mocked.downloadStatus.mockResolvedValueOnce({
      status: 'failed',
      error: 'the portal CAPTCHA was not solved',
    });
    mocked.tender.mockResolvedValueOnce(tender());
    const r = await settle();
    expect(statusMessage(r as never)).toBe(
      'Couldn’t check the status: the portal CAPTCHA was not solved',
    );
  });

  it('checks at most once every 6 hours', () => {
    const now = Date.now();
    const recent = Math.floor((now - 60_000) / 1000);
    expect(statusGate({ last_status_checked_at: recent }).allowed).toBe(false);
    const old = Math.floor((now - STATUS_COOLDOWN_MS - 1000) / 1000);
    expect(statusGate({ last_status_checked_at: old }).allowed).toBe(true);
    expect(statusGate({ last_status_checked_at: null }).allowed).toBe(true);
  });

  it('resumes a check that was running when the app closed', async () => {
    writeJSON('bw.pendingTenderStatus', {
      '2026_PWD_7_1': {
        jobId: 'job-9',
        tenderDbId: 7,
        title: 'Road works',
        beforeStatus: '',
        beforeChecked: 0,
      },
    });
    rehydrateTenderStatus();
    expect(isStatusPending('2026_pwd_7_1')).toBe(true);
    mocked.downloadStatus.mockResolvedValueOnce({ status: 'completed' });
    mocked.tender.mockResolvedValueOnce(
      tender({ status: 'Concluded', last_status_checked_at: 400 }),
    );
    resumeStatusChecks();
    await new Promise(res => setTimeout(res, 20));
    expect(mocked.downloadStatus).toHaveBeenCalledWith(7, 'job-9');
    expect(isStatusPending('2026_PWD_7_1')).toBe(false);
  });

  it('carries the status onto the tender page', () => {
    const t = toTender(tender({ status: 'AOC', last_status_checked_at: 500 }));
    expect(t.status).toBe('AOC');
    expect(t.statusCheckedAt).toBe(500_000);
  });
});
