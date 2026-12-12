import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import {
  BookOpen,
  ChevronRight,
  Filter,
  GraduationCap,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Trash2,
} from 'lucide-react-native';
import { AppHeader } from '../../components/AppHeader';
import { QueryState } from '../../components/QueryState';
import {
  Button,
  Card,
  ConfirmSheet,
  EmptyState,
  FilterChips,
  IconButton,
  KeyValue,
  ListRow,
  Screen,
  SearchField,
  Section,
  SegmentedControl,
  Sheet,
  StatStrip,
  StatusPill,
  TextField,
  Toggle,
  Txt,
} from '../../components/ui';
import { fmtAgo, fromSecs, pad2 } from '../../lib/format';
import {
  useAction,
  useScreener,
  useScreenerBuilder,
  useScreenerRecent,
  useScreenerRules,
  useScreenerStats,
  useScreenerTraining,
} from '../../lib/queries';
import {
  crore,
  RULE_STATUSES,
  RULE_TONE,
  tiersText,
  TRAINING_TONE,
  turnoverText,
  VERDICT_LABEL,
  VERDICT_TONE,
  workTypeLabel,
  WT_LABEL,
} from '../../lib/screener';
import type {
  RuleStatus,
  ScreenerConfig,
  TrainingCandidate,
  TrainingItem,
  TrainingStatus,
  WorkType,
} from '../../lib/types';
import { useSession } from '../../state/session';
import { useTheme } from '../../theme';
import type { RootStackParamList } from '../navigation/types';

type Tab = 'status' | 'rules' | 'training' | 'recent';
type Nav = NativeStackNavigationProp<RootStackParamList>;

// The desktop's Tender Screener tab (TSR), phone-sized: status and the on/off
// switch, rulebook review, the training set and recent results. AI providers,
// work-type keywords, the screener key and document uploads stay on the desktop.
export function TenderScreenerScreen() {
  const screener = useScreener();
  const [tab, setTab] = useState<Tab>('status');
  const cfg = screener.data;

  return (
    <Screen header={<AppHeader back code="TSR" title="Tender Screener" />}>
      {cfg === undefined ? (
        <QueryState
          what="the Tender Screener"
          loading={screener.isPending}
          error={screener.error}
          onRetry={() => screener.refetch()}
        />
      ) : cfg === null ? (
        <Card>
          <EmptyState
            icon={Filter}
            title="This server doesn't have the Tender Screener yet."
            message="It arrives with the latest server deploy."
          />
        </Card>
      ) : (
        <>
          <SegmentedControl<Tab>
            value={tab}
            onChange={setTab}
            options={[
              { value: 'status', label: 'Status' },
              { value: 'rules', label: 'Rules' },
              { value: 'training', label: 'Training' },
              { value: 'recent', label: 'Recent' },
            ]}
          />
          {tab === 'status' ? <StatusTab cfg={cfg} /> : null}
          {tab === 'rules' ? <RulesTab /> : null}
          {tab === 'training' ? <TrainingTab workTypes={cfg.work_types} /> : null}
          {tab === 'recent' ? <RecentTab /> : null}
        </>
      )}
    </Screen>
  );
}

/* ── Status ────────────────────────────────────────────────────────── */

function StatusTab({ cfg }: { cfg: ScreenerConfig }) {
  const stats = useScreenerStats();
  const { run, busy } = useAction();
  const hb = cfg.heartbeat || {};
  const today = stats.data?.today;
  const v = today?.verdicts || {};
  const ai = Object.entries(hb.ai || {})
    .map(([k, n]) => `${k} ${n}`)
    .join(' · ');

  return (
    <>
      <Card>
        <View style={styles.switchRow}>
          <View style={styles.flex}>
            <Txt variant="bodyStrong">Screening</Txt>
            <Txt variant="small" color="ink2">
              Picks "Tenders for you" from the scraped data, per user. Off hides it in
              the apps.
            </Txt>
          </View>
          <Toggle
            value={cfg.enabled}
            label="Tender Screener"
            onChange={on =>
              run('switch', a => a.setScreenerEnabled(on), {
                success: on ? 'Tender Screener switched on' : 'Tender Screener switched off',
                invalidate: ['screener'],
              })
            }
          />
        </View>
      </Card>

      <StatStrip
        items={[
          { label: 'Service', value: cfg.online ? 'Running' : 'No contact', tone: cfg.online ? 'ok' : 'warn' },
          { label: 'Today', value: pad2(today?.tenders || 0) },
          { label: 'Eligible', value: pad2(v.eligible || 0), tone: 'ok' },
          { label: 'Borderline', value: pad2(v.borderline || 0), tone: 'warn' },
        ]}
      />

      <Section title="Service">
        <KeyValue label="Switch" value={cfg.enabled ? 'on' : 'off'} />
        <KeyValue label="Last contact" value={fmtAgo(fromSecs(hb.at))} />
        <KeyValue label="Last screening" value={fmtAgo(fromSecs(hb.last_run))} />
        <KeyValue label="AI answers (last run)" value={ai || 'keywords only'} />
        <KeyValue label="This week" value={`${stats.data?.week.tenders || 0} tenders`} />
        <KeyValue label="Check rules (today)" value={String(v.check_rules || 0)} />
        {hb.builder ? (
          <KeyValue
            label="Rulebook builder"
            value={hb.builder.message || `${hb.builder.read || 0} read · ${hb.builder.proposed || 0} proposed`}
          />
        ) : null}
        <KeyValue label="Screener key" value={cfg.key_set ? 'set' : 'not set'} />
        {(hb.errors || []).length ? (
          <View style={styles.errors}>
            {(hb.errors || []).slice(-5).map((e, i) => (
              <Txt key={i} variant="monoSmall" color="bad">
                {e}
              </Txt>
            ))}
          </View>
        ) : null}
      </Section>

      <View style={styles.actions}>
        <Button
          label="Run now"
          icon={Play}
          variant="primary"
          busy={busy === 'run'}
          onPress={() => run('run', a => a.screenerRunNow(), { success: 'Runs within a minute' })}
        />
        <Button
          label="Re-screen all open"
          icon={RotateCcw}
          busy={busy === 'rescreen'}
          onPress={() =>
            run('rescreen', a => a.screenerRescreen(), {
              success: 'All open tenders will be screened again',
            })
          }
        />
      </View>
      <Txt variant="small" color="ink3" style={styles.note}>
        AI providers, work-type keywords, the screener key and document uploads are set in
        the desktop console.
      </Txt>
    </>
  );
}

/* ── Rules ─────────────────────────────────────────────────────────── */

function RulesTab() {
  const nav = useNavigation<Nav>();
  const [status, setStatus] = useState<RuleStatus>('proposed');
  const rules = useScreenerRules(status);
  const list = rules.data ?? [];

  return (
    <>
      <FilterChips<RuleStatus> value={status} onChange={setStatus} options={RULE_STATUSES} />
      <Txt variant="small" color="ink2" style={styles.note}>
        Learned from the training set; a rule applies only once approved. Similar works
        are count × % of the tender value.
      </Txt>
      {!rules.data ? (
        <QueryState what="rules" loading={rules.isPending} error={rules.error} onRetry={() => rules.refetch()} />
      ) : (
        <Card pad={false}>
          {list.length === 0 ? (
            <EmptyState
              icon={BookOpen}
              title={
                status === 'proposed'
                  ? 'No proposed rules. Add training tenders and train.'
                  : 'None.'
              }
            />
          ) : (
            list.map((r, i) => (
              <ListRow
                key={r.id}
                title={r.dept_name || r.dept_key}
                subtitle={`${workTypeLabel(r.work_type)} · ${tiersText(r.similar?.tiers)}`}
                meta={`${turnoverText(r)} · ${r.agree || 0} of ${r.samples || 0} agree`}
                right={<StatusPill tone={RULE_TONE[r.status] ?? 'neutral'} label={r.status} />}
                divider={i > 0}
                chevron
                onPress={() => nav.navigate('ScreenerRule', { ruleId: r.id })}
              />
            ))
          )}
        </Card>
      )}
    </>
  );
}

/* ── Training ──────────────────────────────────────────────────────── */

function TrainingTab({ workTypes }: { workTypes: WorkType[] }) {
  const t = useTheme();
  const builder = useScreenerBuilder();
  const training = useScreenerTraining();
  const { run, busy } = useAction();
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<TrainingItem | null>(null);
  const b = builder.data?.builder;
  const items = training.data ?? [];

  return (
    <>
      <Section title="Rulebook builder">
        <View style={styles.switchRow}>
          <Txt variant="body" style={styles.flex}>
            Reads the criteria of the training tenders and proposes rules.
          </Txt>
          <Toggle
            value={!!b?.enabled}
            label="Rulebook builder"
            onChange={on =>
              run('builder', a => a.setScreenerBuilder(on), {
                success: on ? 'Builder on' : 'Builder off',
                invalidate: ['screenerBuilder'],
              })
            }
          />
        </View>
        <KeyValue label="Reader model" value={b?.reader || 'not chosen (desktop)'} />
        <KeyValue label="Reads this month" value={`${builder.data?.reads_this_month ?? 0} of ${b?.monthly_cap ?? '—'}`} />
        <View style={styles.actions}>
          <Button
            label="Train now"
            icon={Play}
            variant="primary"
            size="sm"
            disabled={!b?.enabled || !b?.reader}
            busy={busy === 'train'}
            onPress={() =>
              run('train', a => a.screenerTrain(), {
                success: 'Training starts within a minute',
                invalidate: ['screenerTraining'],
              })
            }
          />
          <Button label="Add tender" icon={Plus} size="sm" onPress={() => setAdding(true)} />
        </View>
      </Section>

      {!training.data ? (
        <QueryState what="the training set" loading={training.isPending} error={training.error} onRetry={() => training.refetch()} />
      ) : (
        <Card pad={false}>
          {items.length === 0 ? (
            <EmptyState icon={GraduationCap} title="No training tenders yet." />
          ) : (
            items.map((it, i) => (
              <View
                key={it.id}
                style={[styles.item, i > 0 && { borderTopWidth: 1, borderTopColor: t.colors.hairSoft }]}
              >
                <View style={styles.itemHead}>
                  <Txt variant="bodyStrong" numberOfLines={2} style={styles.flex}>
                    {it.title || 'Uploaded documents'}
                  </Txt>
                  <StatusPill tone={TRAINING_TONE[it.status as TrainingStatus] ?? 'neutral'} label={it.status} />
                </View>
                <Txt variant="monoSmall" color="ink3" numberOfLines={1}>
                  {[it.tender_ref, it.dept_name || it.dept_key].filter(Boolean).join(' · ')}
                </Txt>
                <Txt variant="small" color="ink2">
                  {workTypeLabel(it.work_type)} · {crore(it.value_cr)}
                  {it.source_model ? ` · read by ${it.source_model}` : ''}
                </Txt>
                {it.notes ? (
                  <Txt variant="small" color="ink3">
                    {it.notes}
                  </Txt>
                ) : null}
                {it.error ? (
                  <Txt variant="small" color="bad">
                    {it.error}
                  </Txt>
                ) : null}
                <View style={styles.itemActions}>
                  <Button
                    label="Re-read"
                    icon={RotateCcw}
                    size="sm"
                    busy={busy === `reread:${it.id}`}
                    onPress={() =>
                      run(`reread:${it.id}`, a => a.rereadTraining(it.id), {
                        success: 'Queued to read again',
                        invalidate: ['screenerTraining'],
                      })
                    }
                  />
                  <IconButton icon={Trash2} label="Remove training tender" tone="danger" onPress={() => setRemoving(it)} />
                </View>
              </View>
            ))
          )}
        </Card>
      )}

      <AddTrainingSheet visible={adding} workTypes={workTypes} onClose={() => setAdding(false)} />
      <ConfirmSheet
        visible={!!removing}
        title="Remove this training tender?"
        message="Its evidence goes too. Rules already approved stay as they are."
        confirmLabel={busy?.startsWith('remove') ? 'Removing…' : 'Remove'}
        danger
        onConfirm={async () => {
          const it = removing;
          if (!it) return;
          await run(`remove:${it.id}`, a => a.deleteTraining(it.id), {
            success: 'Training tender removed',
            invalidate: ['screenerTraining'],
          });
          setRemoving(null);
        }}
        onClose={() => setRemoving(null)}
      />
    </>
  );
}

// Search downloaded tenders, pick one, adjust the work type, add.
function AddTrainingSheet({
  visible,
  workTypes,
  onClose,
}: {
  visible: boolean;
  workTypes: WorkType[];
  onClose: () => void;
}) {
  const t = useTheme();
  const { api } = useSession();
  const { run, busy } = useAction();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<TrainingCandidate[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState('');
  const [picked, setPicked] = useState<TrainingCandidate | null>(null);
  const [workType, setWorkType] = useState<WorkType>('other');
  const [notes, setNotes] = useState('');

  const close = () => {
    setPicked(null);
    setNotes('');
    onClose();
  };
  const search = async () => {
    setSearching(true);
    setError('');
    try {
      setResults(await api.trainingCandidates(query.trim()));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSearching(false);
    }
  };

  return (
    <Sheet visible={visible} onClose={close} title="Add a training tender">
      <ScrollView style={styles.sheetScroll} contentContainerStyle={styles.sheetBody} keyboardShouldPersistTaps="handled">
        {!picked ? (
          <>
            <SearchField value={query} onChangeText={setQuery} placeholder="Tender ID, title or department" />
            <Button label="Search downloaded tenders" icon={RefreshCw} busy={searching} onPress={search} block />
            {error ? (
              <Txt variant="small" color="bad">
                {error}
              </Txt>
            ) : null}
            {results && results.length === 0 ? (
              <Txt variant="small" color="ink3">
                No downloaded tenders match.
              </Txt>
            ) : null}
            {(results || []).map(c => (
              <Pressable
                key={c.id}
                accessibilityRole="button"
                accessibilityLabel={`Pick ${c.title}`}
                onPress={() => {
                  setPicked(c);
                  setWorkType(c.work_type || 'other');
                }}
                style={({ pressed }) => [
                  styles.candidate,
                  { borderColor: t.colors.hair, backgroundColor: pressed ? t.colors.raised : t.colors.surface },
                ]}
              >
                <View style={styles.flex}>
                  <Txt variant="bodyStrong" numberOfLines={2}>
                    {c.title}
                  </Txt>
                  <Txt variant="monoSmall" color="ink3" numberOfLines={1}>
                    {c.tender_id} · {c.dept_name}
                  </Txt>
                  <Txt variant="small" color="ink2">
                    {crore(c.value_cr)} · {workTypeLabel(c.work_type)}
                  </Txt>
                </View>
                <ChevronRight size={18} color={t.colors.ink3} />
              </Pressable>
            ))}
          </>
        ) : (
          <>
            <Txt variant="bodyStrong">{picked.title}</Txt>
            <Txt variant="monoSmall" color="ink3">
              {picked.tender_id} · {picked.dept_name} · {crore(picked.value_cr)}
            </Txt>
            <Txt variant="label">Work type</Txt>
            <FilterChips<WorkType>
              value={workType}
              onChange={setWorkType}
              options={workTypes.map(w => ({ value: w, label: WT_LABEL[w] ?? w }))}
            />
            <TextField
              label="Note for the reader (optional)"
              value={notes}
              onChangeText={setNotes}
              placeholder="e.g. criteria in NIT clause 4"
            />
            <Button
              label="Add to training"
              icon={Plus}
              variant="primary"
              block
              busy={busy === 'addTraining'}
              onPress={async () => {
                const ok = await run('addTraining', a => a.addTraining(picked, workType, notes.trim()), {
                  success: 'Added to the training set',
                  invalidate: ['screenerTraining'],
                });
                if (ok !== undefined) close();
              }}
            />
            <Button label="Pick another tender" variant="ghost" block onPress={() => setPicked(null)} />
          </>
        )}
      </ScrollView>
    </Sheet>
  );
}

/* ── Recent ────────────────────────────────────────────────────────── */

function RecentTab() {
  const recent = useScreenerRecent();
  const items = recent.data ?? [];
  if (!recent.data) {
    return <QueryState what="recent results" loading={recent.isPending} error={recent.error} onRetry={() => recent.refetch()} />;
  }
  return (
    <Card pad={false}>
      {items.length === 0 ? (
        <EmptyState icon={Filter} title="Nothing screened yet." />
      ) : (
        items.map((i, n) => (
          <ListRow
            key={`${i.tender_db_id}:${i.evaluated_at}`}
            title={i.title || `Tender #${i.tender_db_id}`}
            subtitle={[i.tender_id, i.dept_name].filter(Boolean).join(' · ')}
            meta={`${crore(i.value_cr)} · ${workTypeLabel(i.work_type)} · ${fmtAgo(fromSecs(i.evaluated_at))}`}
            right={
              i.verdict ? (
                <StatusPill tone={VERDICT_TONE[i.verdict] ?? 'neutral'} label={VERDICT_LABEL[i.verdict] ?? i.verdict} />
              ) : undefined
            }
            divider={n > 0}
          />
        ))
      )}
    </Card>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  switchRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 4 },
  note: { paddingHorizontal: 2 },
  errors: { gap: 2, marginTop: 8 },
  item: { padding: 14, gap: 4 },
  itemHead: { flexDirection: 'row', alignItems: 'flex-start', gap: 8 },
  itemActions: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 6 },
  sheetScroll: { maxHeight: 560 },
  sheetBody: { padding: 16, gap: 10 },
  candidate: { flexDirection: 'row', alignItems: 'center', gap: 10, borderWidth: 1, padding: 12 },
});
