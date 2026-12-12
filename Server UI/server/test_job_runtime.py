import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


SOURCE_DIR = Path(__file__).resolve().parent


class DurableJobRuntimeTests(unittest.TestCase):
    def _isolated_server_copy(self, root: Path) -> Path:
        for source in SOURCE_DIR.glob("*.py"):
            if source.name.startswith("test_"):
                continue
            shutil.copy2(source, root / source.name)
        return root

    def _run(self, root: Path, source: str, timeout: int = 30) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        for key in (
            "K_SERVICE",
            "DATABASE_URL",
            "POSTGRES_URL",
            "POSTGRES_CONNECTION_STRING",
            "GOOGLE_DRIVE_FOLDER_ID",
        ):
            env.pop(key, None)
        env["BIDMANAGER_ENV"] = "local"
        return subprocess.run(
            [sys.executable, "-c", textwrap.dedent(source)],
            cwd=root,
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )

    def test_queue_cancel_retry_and_captcha_are_durable(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-job-test-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                """
                import time
                import api_server as api

                def wait_for(job_id, wanted, timeout=8):
                    deadline = time.time() + timeout
                    while time.time() < deadline:
                        with api._job_lock:
                            status = api._jobs[job_id]['status']
                        if status in wanted:
                            return status
                        time.sleep(0.05)
                    raise AssertionError((job_id, status, wanted))

                def cancellable(_website_id):
                    for _ in range(200):
                        api.core.check_job_cancelled()
                        time.sleep(0.02)
                    return True

                api.core.ScraperBackend.fetch_organisations_logic = staticmethod(cancellable)
                api._queue_limit = lambda: 1
                first = api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id']
                assert wait_for(first, {'running'}) == 'running'
                try:
                    api._enqueue_job('fetch_organisations', {'website_id': 1})
                    raise AssertionError('queue limit was not enforced')
                except api.HTTPException as exc:
                    assert exc.status_code == 429
                api.admin_cancel_job(first, None)
                assert wait_for(first, {'cancelled'}) == 'cancelled'

                with api.get_db() as conn:
                    row = conn.execute(
                        'SELECT status,cancel_requested FROM background_jobs WHERE id=?',
                        (first,),
                    ).fetchone()
                assert row[0] == 'cancelled' and int(row[1]) == 1

                api.core.ScraperBackend.fetch_organisations_logic = staticmethod(lambda _website_id: True)
                api._queue_limit = lambda: 25
                retried = api.admin_retry_job(first, None)['job_id']
                assert wait_for(retried, {'completed'}) == 'completed'

                def captcha_job(_website_id):
                    answer = api.core.request_manual_captcha(
                        b'fake-png', context='Lifecycle test', timeout=5
                    )
                    return answer == 'ABCD'

                api.core.ScraperBackend.fetch_organisations_logic = staticmethod(captcha_job)
                cap_job = api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id']
                deadline = time.time() + 5
                pending = None
                while time.time() < deadline and not pending:
                    pending = api.get_pending_captcha()
                    if not pending:
                        time.sleep(0.05)
                assert pending and pending['job_id'] == cap_job
                api.submit_captcha(
                    api.CaptchaSubmitRequest(request_id=pending['request_id'], text='ABCD')
                )
                assert wait_for(cap_job, {'completed'}) == 'completed'
                with api.get_db() as conn:
                    cap = conn.execute(
                        'SELECT status,response_text FROM captcha_requests WHERE id=?',
                        (pending['request_id'],),
                    ).fetchone()
                assert cap[0] == 'answered' and cap[1] == 'ABCD'
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_queued_job_recovers_after_process_restart(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-recovery-test-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            first = self._run(
                root,
                """
                import time
                import api_server as api
                job_id = 'job_restart_recovery_test'
                job = {
                    'status':'queued', 'action':'archive_completed_tenders',
                    'payload':{'website_id':1}, 'result':None, 'error':'', 'logs':[],
                    'progress':0, 'created_at':time.time(), 'started_at':None,
                    'finished_at':None, 'heartbeat_at':time.time(),
                    'cancel_requested':False, 'attempt_count':0, 'worker_id':'',
                    'website_id':1, 'tender_id':None, 'mode':None,
                }
                with api._job_lock:
                    api._jobs[job_id] = job
                api._persist_job(job_id, job)
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)

            second = self._run(
                root,
                """
                import time
                import api_server as api
                job_id = 'job_restart_recovery_test'
                deadline = time.time() + 8
                while time.time() < deadline:
                    with api._job_lock:
                        status = api._jobs[job_id]['status']
                    if status in {'completed', 'failed'}:
                        break
                    time.sleep(0.05)
                assert status == 'completed', status
                with api.get_db() as conn:
                    row = conn.execute(
                        'SELECT status,attempt_count FROM background_jobs WHERE id=?',
                        (job_id,),
                    ).fetchone()
                assert row[0] == 'completed' and int(row[1]) == 1
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)

    def test_running_job_is_requeued_after_a_worker_restart(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-restart-resume-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            first = self._run(
                root,
                """
                import time
                import api_server as api

                def running(job_id, action, attempt_count, cancel=False):
                    now = time.time()
                    job = {
                        'status':'running', 'action':action, 'payload':{'website_id':1},
                        'result':None, 'error':'', 'logs':[], 'progress':10,
                        'created_at':now-30, 'started_at':now-25, 'finished_at':None,
                        'heartbeat_at':now-25, 'cancel_requested':cancel,
                        'attempt_count':attempt_count, 'worker_id':'dead-worker',
                        'website_id':1, 'tender_id':None, 'mode':None,
                    }
                    with api._job_lock:
                        api._jobs[job_id] = job
                    api._persist_job(job_id, job)

                api.core.ScraperBackend.set_setting('retry_attempts', '3')
                running('job_resume_me', 'archive_completed_tenders', 1)
                running('job_gave_up', 'archive_completed_tenders', 3)
                running('job_was_cancelled', 'archive_completed_tenders', 1, cancel=True)
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)

            second = self._run(
                root,
                """
                import time
                import api_server as api

                want = ('completed', 'failed', 'cancelled')
                deadline = time.time() + 20
                while time.time() < deadline:
                    with api._job_lock:
                        sts = [api._jobs.get(j, {}).get('status')
                               for j in ('job_resume_me', 'job_gave_up', 'job_was_cancelled')]
                    if all(s in want for s in sts):
                        break
                    time.sleep(0.05)

                with api.get_db() as conn:
                    rows = {r[0]: (r[1], r[2]) for r in conn.execute(
                        "SELECT id,status,error FROM background_jobs WHERE id IN "
                        "('job_resume_me','job_gave_up','job_was_cancelled')"
                    ).fetchall()}
                assert rows['job_resume_me'][0] == 'completed', rows['job_resume_me']
                assert rows['job_gave_up'][0] == 'failed', rows['job_gave_up']
                assert 'stopped 3 times' in rows['job_gave_up'][1], rows['job_gave_up']
                assert rows['job_was_cancelled'][0] == 'cancelled', rows['job_was_cancelled']
                api._scheduler_stop.set()
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
                timeout=45,
            )
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)

    def test_operational_gates_concurrency_scheduler_and_retention(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-settings-test-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                """
                import os
                import threading
                import time
                import api_server as api

                api.core.ScraperBackend.set_setting('read_only_mode', 'true')
                try:
                    api._enqueue_job('fetch_organisations', {'website_id': 1})
                    raise AssertionError('read-only gate was not enforced')
                except api.HTTPException as exc:
                    assert exc.status_code == 423
                api.core.ScraperBackend.set_setting('read_only_mode', 'false')
                api.core.ScraperBackend.set_setting('drain_mode', 'true')
                try:
                    api._enqueue_job('fetch_organisations', {'website_id': 1})
                    raise AssertionError('drain gate was not enforced')
                except api.HTTPException as exc:
                    assert exc.status_code == 423
                api.core.ScraperBackend.set_setting('drain_mode', 'false')

                state = {'active': 0, 'maximum': 0}
                lock = threading.Lock()
                def tracked(_website_id):
                    with lock:
                        state['active'] += 1
                        state['maximum'] = max(state['maximum'], state['active'])
                    time.sleep(0.2)
                    with lock:
                        state['active'] -= 1
                    return True
                def wait_all(ids):
                    deadline = time.time() + 8
                    while time.time() < deadline:
                        with api._job_lock:
                            statuses = [api._jobs[job_id]['status'] for job_id in ids]
                        if all(status == 'completed' for status in statuses):
                            return
                        time.sleep(0.05)
                    raise AssertionError(statuses)

                api.core.ScraperBackend.fetch_organisations_logic = staticmethod(tracked)
                api.core.ScraperBackend.set_setting('max_concurrent_sessions', '1')
                ids = [api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id'] for _ in range(2)]
                wait_all(ids)
                assert state['maximum'] == 1, state

                state.update(active=0, maximum=0)
                api.core.ScraperBackend.set_setting('max_concurrent_sessions', '2')
                ids = [api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id'] for _ in range(2)]
                wait_all(ids)
                assert state['maximum'] == 2, state

                api.core.ScraperBackend.download_single_tender_logic = staticmethod(
                    lambda _tender_id, _mode: time.sleep(0.3) or True
                )
                api.core.ScraperBackend.set_setting('dedupe_by_tender_id', 'true')
                first = api._enqueue_job('download_single_tender', {'tender_db_id': 42, 'mode': 'full'})
                duplicate = api._enqueue_job('download_single_tender', {'tender_db_id': 42, 'mode': 'full'})
                assert duplicate['job_id'] == first['job_id'], (first, duplicate)
                wait_all([first['job_id']])

                original_callable = api._job_callable
                requeue_calls = {'count': 0}
                def requeue_once(_action, _payload):
                    requeue_calls['count'] += 1
                    if requeue_calls['count'] == 1:
                        raise api.core.JobRequeueError('captcha answer timed out')
                    return True
                api._job_callable = requeue_once
                api.core.ScraperBackend.set_setting('retry_attempts', '2')
                requeued_id = api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id']
                wait_all([requeued_id])
                durable_deadline = time.time() + 3
                while True:
                    with api.get_db() as conn:
                        requeued_row = conn.execute(
                            'SELECT status,attempt_count FROM background_jobs WHERE id=?', (requeued_id,)
                        ).fetchone()
                    if requeued_row[0] == 'completed' and int(requeued_row[1]) == 2:
                        break
                    if time.time() >= durable_deadline:
                        break
                    time.sleep(0.02)
                assert requeued_row[0] == 'completed' and int(requeued_row[1]) == 2, requeued_row
                api._job_callable = original_callable

                timeout_id = 'job_lifetime_test'
                timeout_job = {
                    'status':'queued','action':'fetch_organisations','payload':{'website_id':1},
                    'result':None,'error':'','logs':[],'progress':0,
                    'created_at':time.time()-120,'started_at':time.time()-120,
                    'finished_at':None,'heartbeat_at':time.time()-120,
                    'cancel_requested':False,'attempt_count':0,'worker_id':'',
                    'website_id':1,'tender_id':None,'mode':None,
                }
                with api._job_lock:
                    api._jobs[timeout_id] = timeout_job
                api._persist_job(timeout_id, timeout_job)
                api.core.ScraperBackend.set_setting('job_ttl_minutes', '1')
                assert api._job_cancel_requested(timeout_id) is True
                with api.get_db() as conn:
                    timeout_row = conn.execute(
                        'SELECT status,error FROM background_jobs WHERE id=?', (timeout_id,)
                    ).fetchone()
                assert timeout_row[0] == 'cancelled'
                assert 'configured 1-minute lifetime' in timeout_row[1]

                # job_ttl_minutes caps RUNNING time only. A job still queued is
                # held to job_queue_ttl_minutes instead, so a backlog is not
                # reaped before it ever gets a worker.
                queued_id = 'job_queued_ttl_test'
                queued_job = dict(timeout_job)
                queued_job.update(
                    id=queued_id, status='queued', started_at=None,
                    finished_at=None, cancel_requested=False, error='',
                )
                with api._job_lock:
                    api._jobs[queued_id] = queued_job
                api._persist_job(queued_id, queued_job)
                api.core.ScraperBackend.set_setting('job_queue_ttl_minutes', '720')
                assert api._job_cancel_requested(queued_id) is False, 'queued job reaped by the runtime cap'
                api.core.ScraperBackend.set_setting('job_queue_ttl_minutes', '1')
                assert api._job_cancel_requested(queued_id) is True
                with api.get_db() as conn:
                    queued_row = conn.execute(
                        'SELECT status,error FROM background_jobs WHERE id=?', (queued_id,)
                    ).fetchone()
                assert queued_row[0] == 'cancelled'
                assert 'never started' in queued_row[1], queued_row[1]
                api.core.ScraperBackend.set_setting('job_queue_ttl_minutes', '720')

                old_id = 'job_expired_test'
                old = {
                    'status':'completed','action':'fetch_organisations','payload':{'website_id':1},
                    'result':True,'error':'','logs':[],'progress':100,
                    'created_at':time.time()-(3*86400),'started_at':time.time()-(3*86400)+10,
                    'finished_at':time.time()-(3*86400)+60,'heartbeat_at':time.time()-(3*86400)+60,
                    'cancel_requested':False,'attempt_count':1,'worker_id':'old',
                    'website_id':1,'tender_id':None,'mode':None,
                }
                with api._job_lock:
                    api._jobs[old_id] = old
                api._persist_job(old_id, old)
                os.environ['BIDMANAGER_JOB_HISTORY_DAYS'] = '1'
                assert api._cleanup_expired_jobs() >= 1
                with api.get_db() as conn:
                    assert conn.execute('SELECT id FROM background_jobs WHERE id=?',(old_id,)).fetchone() is None

                api._scheduler_stop.set()
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_admin_jobs_batches_display_label_queries(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-jobs-list-test-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                """
                import time
                import api_server as api

                with api.get_db() as conn:
                    website = conn.execute('SELECT id,name FROM websites ORDER BY id LIMIT 1').fetchone()
                    website_id = int(website[0])
                    cursor = conn.execute(
                        'INSERT INTO tenders (website_id,tender_id,title) VALUES (?,?,?)',
                        (website_id, 'BATCH-JOB-TENDER', 'Batch job tender'),
                    )
                    tender_db_id = int(cursor.lastrowid)
                    conn.commit()

                now = time.time()
                base_job = {
                    'status':'completed', 'action':'fetch_tenders', 'payload':{},
                    'result':True, 'error':'', 'logs':[], 'progress':100,
                    'created_at':now, 'started_at':now, 'finished_at':now,
                    'heartbeat_at':now, 'cancel_requested':False,
                    'attempt_count':1, 'worker_id':'test', 'mode':None,
                }
                with api._job_lock:
                    api._jobs['website-job'] = {
                        **base_job, 'website_id':website_id, 'tender_id':None,
                    }
                    api._jobs['tender-job'] = {
                        **base_job, 'website_id':None, 'tender_id':tender_db_id,
                    }

                # The list endpoint must use its batch maps, never the legacy
                # one-query-per-job display helpers.
                api._job_website_label = lambda _id: (_ for _ in ()).throw(AssertionError('N+1 website query'))
                api._job_tender_display = lambda _id: (_ for _ in ()).throw(AssertionError('N+1 tender query'))
                response = api.admin_jobs('', None)
                rows = {row['id']: row for row in response['jobs']}
                assert rows['website-job']['portal'] == str(website[1])
                assert rows['tender-job']['portal'] == str(website[1])
                assert rows['tender-job']['tenderId'] == 'BATCH-JOB-TENDER'
                api._scheduler_stop.set()
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_download_single_tender_job_reflects_real_outcome(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-dl-outcome-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                """
                import time
                import api_server as api

                def wait_for(job_id, timeout=8):
                    deadline = time.time() + timeout
                    while time.time() < deadline:
                        with api._job_lock:
                            status = api._jobs[job_id]['status']
                        if status in ('completed', 'failed', 'cancelled'):
                            return status
                        time.sleep(0.02)
                    raise AssertionError('timed out: ' + job_id)

                with api.get_db() as conn:
                    wid = int(conn.execute('SELECT id FROM websites ORDER BY id LIMIT 1').fetchone()[0])
                    conn.execute("UPDATE websites SET portal_type='nic' WHERE id=?", (wid,))  # the NIC path
                    cur = conn.execute(
                        'INSERT INTO tenders (website_id,tender_id,title) VALUES (?,?,?)',
                        (wid, 'DL-OUTCOME', 'Download outcome tender'),
                    )
                    tender_db_id = int(cur.lastrowid)
                    conn.commit()

                # Browser/session failed -> download_tenders_logic returns False.
                api.core.ScraperBackend.download_tenders_logic = staticmethod(
                    lambda *a, **k: False
                )
                failed = api._enqueue_job('download_single_tender', {'tender_db_id': tender_db_id, 'mode': 'full'})['job_id']
                assert wait_for(failed) == 'failed', 'expected failed'

                # Download ran fine -> True -> job completes.
                api.core.ScraperBackend.download_tenders_logic = staticmethod(
                    lambda *a, **k: True
                )
                api.core.ScraperBackend.set_setting('dedupe_by_tender_id', 'false')
                ok = api._enqueue_job('download_single_tender', {'tender_db_id': tender_db_id, 'mode': 'full'})['job_id']
                assert wait_for(ok) == 'completed', 'expected completed'

                api._scheduler_stop.set()
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_clear_finished_archives_jobs_and_failed_ones_can_retry(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-job-test-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                """
                import time
                import api_server as api

                def wait_for(job_id, timeout=8):
                    deadline = time.time() + timeout
                    while time.time() < deadline:
                        with api._job_lock:
                            status = api._jobs[job_id]['status']
                        if status in {'completed', 'failed'}:
                            return status
                        time.sleep(0.05)
                    raise AssertionError((job_id, status))

                def boom(_website_id):
                    raise RuntimeError('portal down')

                api.core.ScraperBackend.fetch_organisations_logic = staticmethod(boom)
                bad = api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id']
                assert wait_for(bad) == 'failed'
                api.core.ScraperBackend.fetch_organisations_logic = staticmethod(lambda _w: True)
                api.core.ScraperBackend.set_setting('dedupe_by_tender_id', 'false')
                good = api._enqueue_job('fetch_organisations', {'website_id': 2})['job_id']
                assert wait_for(good) == 'completed'

                api.admin_purge_jobs(None)
                live = {j['id'] for j in api.admin_jobs('', None)['jobs']}
                assert bad not in live and good not in live, live
                arch = {j['id']: j for j in api.admin_jobs_archive(30, None)['jobs']}
                assert arch[bad]['status'] == 'failed' and arch[bad]['archived'], arch
                assert arch[good]['status'] == 'done', arch
                assert 'portal down' in arch[bad]['error'], arch[bad]

                # Clearing again does not duplicate or fail.
                api.admin_purge_jobs(None)
                assert len(api.admin_jobs_archive(30, None)['jobs']) == 2

                # A cleared failed job can still be retried.
                again = api.admin_retry_job(bad, None)['job_id']
                assert wait_for(again) == 'completed'
                api._scheduler_stop.set()
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_scheduled_job_starved_in_the_queue_is_retried_not_counted_as_run(self):
        # A scheduled job cancelled before it ever got a worker must not consume
        # its interval: next_run_at is pulled back to a retry today, and
        # last_run_at stays put because nothing actually ran.
        with tempfile.TemporaryDirectory(prefix="bidmanager-starved-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                """
                import time
                import api_server as api
                api._scheduler_stop.set()

                now = time.time()
                stale_last_run = now - 3 * 86400
                with api.get_db() as conn:
                    conn.execute("INSERT INTO websites (name,url,status_url) VALUES ('Portal Z','https://z.example','')")
                    wid = conn.execute("SELECT id FROM websites WHERE name='Portal Z'").fetchone()[0]
                    conn.execute(
                        "INSERT INTO saved_custom_jobs (owner_name,name,website_id,job_type,"
                        "org_ids_json,tender_ids_json,all_organizations,all_tenders,download_mode,"
                        "schedule_enabled,schedule_mode,interval_minutes,scheduled_for_at,"
                        "next_run_at,last_run_at,last_job_id,created_by,created_at,updated_at,run_days) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ('(bookmarks)', 'Bookmarks Z', wid, 'scrape', '[1]', '[]', 0, 0, 'full',
                         1, 'interval', 1440, 0, now + 86400, stale_last_run, 'job_starved',
                         'user', now, now, 'mon,tue,wed,thu,fri,sat,sun'),
                    )
                    conn.commit()

                # No downtime, every weekday allowed -> the retry slot is simply "soon".
                for key, value in (('scheduler_downtime_from',''), ('scheduler_downtime_to',''),
                                   ('scheduler_downtime_days',''), ('job_queue_ttl_minutes','1')):
                    api.core.ScraperBackend.set_setting(key, value)

                job = {
                    'id':'job_starved','status':'queued','action':'fetch_tenders_selected',
                    'payload':{'website_id':wid},'result':None,'error':'','logs':[],'progress':0,
                    'created_at':now - 10*3600,'started_at':None,'finished_at':None,
                    'heartbeat_at':now - 10*3600,'cancel_requested':False,'attempt_count':0,
                    'worker_id':'','website_id':wid,'tender_id':None,'mode':None,
                }
                with api._job_lock:
                    api._jobs['job_starved'] = job
                api._persist_job('job_starved', job)

                before = time.time()
                api._run_job('job_starved')   # returns early: never acquires a slot

                with api.get_db() as conn:
                    next_run, last_run = conn.execute(
                        "SELECT next_run_at,last_run_at FROM saved_custom_jobs WHERE last_job_id='job_starved'"
                    ).fetchone()
                    status, error = conn.execute(
                        "SELECT status,error FROM background_jobs WHERE id='job_starved'"
                    ).fetchone()

                assert status == 'cancelled', status
                assert 'never started' in error, error
                # Pulled back to the ~15 minute retry, not left a day out.
                expected = before + api._STARVED_JOB_RETRY_SECONDS
                assert expected - 60 <= next_run <= expected + 60, (next_run, expected)
                # Nothing ran, so the last successful run is untouched.
                assert abs(last_run - stale_last_run) < 1, (last_run, stale_last_run)
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_consolidated_pass_serves_the_longest_waiting_website_first(self):
        # With max_concurrent_sessions=1 whoever is queued first wins the slot,
        # so the website that has gone longest without a run must be enqueued
        # first -- regardless of its website id.
        with tempfile.TemporaryDirectory(prefix="bidmanager-fairness-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                """
                import json
                import time
                import api_server as api
                api._scheduler_stop.set()

                now = time.time()
                with api.get_db() as conn:
                    ids = {}
                    # 'Y' gets the LOWER website id but ran an hour ago;
                    # 'Z' gets the HIGHER id and has not run for 10 days.
                    for label, last_run in (('Y', now - 3600), ('Z', now - 10 * 86400)):
                        conn.execute(
                            "INSERT INTO websites (name,url,status_url) VALUES (?,?,'')",
                            ('Portal ' + label, 'https://%s.example' % label.lower()),
                        )
                        wid = conn.execute(
                            "SELECT id FROM websites WHERE name=?", ('Portal ' + label,)
                        ).fetchone()[0]
                        conn.execute(
                            "INSERT INTO organizations (website_id,name,tender_count,tenders_url) "
                            "VALUES (?,?,1,'https://x.test')", (wid, 'Org ' + label),
                        )
                        oid = conn.execute(
                            "SELECT id FROM organizations WHERE name=?", ('Org ' + label,)
                        ).fetchone()[0]
                        conn.execute(
                            "INSERT INTO saved_custom_jobs (owner_name,name,website_id,job_type,"
                            "org_ids_json,tender_ids_json,all_organizations,all_tenders,download_mode,"
                            "schedule_enabled,schedule_mode,interval_minutes,scheduled_for_at,"
                            "next_run_at,last_run_at,created_by,created_at,updated_at,run_days) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            ('(bookmarks)', 'Bookmarks ' + label, wid, 'scrape',
                             json.dumps([oid]), '[]', 0, 0, 'full', 1, 'interval', 1440,
                             0, now - 60, last_run, 'user', now, now,
                             'mon,tue,wed,thu,fri,sat,sun'),
                        )
                        ids[label] = wid
                    conn.commit()
                assert ids['Y'] < ids['Z'], ids

                for key, value in (('scheduler_downtime_from',''), ('scheduler_downtime_to',''),
                                   ('scheduler_downtime_days',''), ('schedule_enabled','true')):
                    api.core.ScraperBackend.set_setting(key, value)

                order = []
                def fake_enqueue(action, payload=None):
                    order.append(int((payload or {}).get('website_id')))
                    return {'job_id': 'job_%d' % len(order), 'status': 'queued', 'created': True}
                api._enqueue_job = fake_enqueue

                # The scheduler thread claims the lease during import; drop it so
                # this pass is the one that runs.
                with api.get_db() as conn:
                    conn.execute("DELETE FROM scheduler_leases")
                    conn.commit()

                api._run_consolidated_scrape_pass()

                assert order, 'nothing was enqueued'
                assert order[0] == ids['Z'], (order, ids)
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    # Shared set-up for the stall watchdog tests: a fake fetch_organisations the
    # test drives per website, a fake browser whose quit() is how the watchdog
    # breaks a hung Selenium call, and helpers to wait for job states. Time is
    # simulated by passing a future `now` to _stall_watchdog_tick().
    _STALL_PRELUDE = """
        import threading
        import time
        import api_server as api
        api._scheduler_stop.set()
        api._stall_watchdog_stop.set()
        api.core.ScraperBackend.set_setting('max_concurrent_sessions', '1')

        class FakeDriver:
            def __init__(self):
                self.closed = threading.Event()
            def set_page_load_timeout(self, _seconds):
                pass
            def quit(self):
                self.closed.set()

        calls = []                       # (website_id, call number) in start order
        behaviour = {}                   # website_id -> list of per-call modes
        zombie_release = threading.Event()

        def fake_fetch(website_id):
            website_id = int(website_id)
            n = sum(1 for w, _ in calls if w == website_id) + 1
            calls.append((website_id, n))
            modes = behaviour.get(website_id, ['ok'])
            mode = modes[min(n, len(modes)) - 1]
            if mode == 'hang':           # hung Selenium call: only a closed browser ends it
                driver = api.core.register_job_driver(FakeDriver())
                if not driver.closed.wait(30):
                    raise AssertionError('browser was never closed')
                raise RuntimeError('invalid session id: browser closed')
            if mode == 'zombie':         # ignores the closed browser entirely
                api.core.register_job_driver(FakeDriver())
                zombie_release.wait(30)
                return True
            time.sleep(0.2)
            return True

        api.core.ScraperBackend.fetch_organisations_logic = staticmethod(fake_fetch)

        def status(job_id):
            with api._job_lock:
                return dict(api._jobs[job_id])

        def wait_for(job_id, wanted, attempt=None, timeout=15):
            deadline = time.time() + timeout
            while time.time() < deadline:
                job = status(job_id)
                if job['status'] in wanted and (attempt is None or job.get('attempt_count') == attempt) \\
                        and (job['status'] != 'running' or job_id in api._job_resources):
                    return job
                time.sleep(0.05)
            raise AssertionError((job_id, wanted, status(job_id)))

        def tick(minutes_ahead):
            api._stall_watchdog_tick(now=time.time() + minutes_ahead * 60)
    """

    def test_stalled_job_steps_aside_and_retries_after_the_queue(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-stall-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                textwrap.dedent(self._STALL_PRELUDE) + textwrap.dedent("""
                behaviour[1] = ['hang', 'ok']          # stalls once, fine on the retry
                a = api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id']
                wait_for(a, {'running'})
                b = api._enqueue_job('fetch_organisations', {'website_id': 2})['job_id']
                time.sleep(0.3)
                assert status(b)['status'] == 'queued'  # B is stuck behind the hung A

                tick(4)                                  # under 5 min: left alone
                assert status(a)['status'] == 'running' and not status(a).get('stalled')

                tick(6)                                  # over 5 min: stopped, B gets the slot
                wait_for(b, {'completed'})
                wait_for(a, {'completed'})
                assert calls == [(1, 1), (2, 1), (1, 2)], calls   # A retried only after B
                final = status(a)
                assert final['stall_retries'] == 1, final
                assert api._running_job_slots == 0 and not api._slot_holders
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_stall_on_the_retry_aborts_after_ten_minutes(self):
        with tempfile.TemporaryDirectory(prefix="bidmanager-stall-abort-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                textwrap.dedent(self._STALL_PRELUDE) + textwrap.dedent("""
                behaviour[1] = ['hang', 'hang']
                a = api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id']
                wait_for(a, {'running'}, attempt=1)
                tick(6)
                # Queue is otherwise empty, so the retry starts straight away.
                wait_for(a, {'running'}, attempt=2)
                tick(6)                                  # the retry gets 10 min, not 5
                assert status(a)['status'] == 'running', status(a)
                tick(11)
                final = wait_for(a, {'cancelled'})
                assert 'aborted' in final['error'], final['error']
                assert calls == [(1, 1), (1, 2)], calls          # no third attempt
                time.sleep(0.5)
                assert status(a)['status'] == 'cancelled'
                assert api._running_job_slots == 0 and not api._deferred_stalled_jobs
                with api.get_db() as conn:
                    row = conn.execute('SELECT status,error FROM background_jobs WHERE id=?', (a,)).fetchone()
                assert row[0] == 'cancelled' and 'aborted' in row[1], row
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_job_that_ignores_its_closed_browser_loses_its_slot(self):
        # The thread stays stuck even after its browser is closed. After the
        # grace period the watchdog frees the slot, the queue moves on, the job
        # is retried, and when the stuck thread finally returns it changes nothing.
        with tempfile.TemporaryDirectory(prefix="bidmanager-stall-zombie-") as tmp:
            root = self._isolated_server_copy(Path(tmp))
            result = self._run(
                root,
                textwrap.dedent(self._STALL_PRELUDE) + textwrap.dedent("""
                behaviour[1] = ['zombie', 'ok']
                a = api._enqueue_job('fetch_organisations', {'website_id': 1})['job_id']
                wait_for(a, {'running'})
                b = api._enqueue_job('fetch_organisations', {'website_id': 2})['job_id']

                tick(6)                                  # stalled; browser closed, thread ignores it
                time.sleep(0.5)
                assert status(b)['status'] == 'queued', status(b)
                tick(6 + 2)                              # past the 60 s grace: slot taken back
                wait_for(b, {'completed'})
                wait_for(a, {'completed'}, attempt=2)    # retried after B, while the old thread is still stuck
                assert calls == [(1, 1), (2, 1), (1, 2)], calls

                zombie_release.set()                     # the stuck thread finally returns "success"
                time.sleep(1.0)
                final = status(a)
                assert final['status'] == 'completed' and final['attempt_count'] == 2, final
                assert api._running_job_slots == 0 and not api._slot_holders, (api._running_job_slots, api._slot_holders)
                assert not api._orphaned_runs, api._orphaned_runs
                api._job_executor.shutdown(wait=True, cancel_futures=True)
                """),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
