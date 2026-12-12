import React, { useState } from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import type { NativeStackScreenProps } from '@react-navigation/native-stack';
import { Check, Pencil, RotateCcw, Trash2, X } from 'lucide-react-native';
import { AppHeader } from '../../components/AppHeader';
import { QueryState } from '../../components/QueryState';
import {
  Button,
  Card,
  ConfirmSheet,
  FilterChips,
  IconButton,
  KeyValue,
  Screen,
  Section,
  SegmentedControl,
  Sheet,
  StatusPill,
  TextField,
  Txt,
} from '../../components/ui';
import { fmtDateTime, fromSecs } from '../../lib/format';
import { useAction, useScreener, useScreenerRuleEvidence } from '../../lib/queries';
import {
  crore,
  parseTiers,
  RULE_TONE,
  tiersInput,
  tiersText,
  turnoverText,
  workTypeLabel,
  WT_LABEL,
} from '../../lib/screener';
import type { RuleInput, ScreenerRule, WorkType } from '../../lib/types';
import { useTheme } from '../../theme';
import type { RootStackParamList } from '../navigation/types';

type Props = NativeStackScreenProps<RootStackParamList, 'ScreenerRule'>;
type Basis = 'avg' | 'total' | 'fixed' | 'none';

const refresh = ['screenerRule', 'screenerRules'];

// One rulebook rule (the desktop's rulebook row + its evidence): what it asks,
// the sample tenders it was learned from, approve / reject / re-learn, edit, delete.
export function ScreenerRuleScreen({ route, navigation }: Props) {
  const t = useTheme();
  const id = Number(route.params.ruleId);
  const data = useScreenerRuleEvidence(id);
  const screener = useScreener();
  const { run, busy } = useAction();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const r = data.data?.rule;
  const evidence = data.data?.evidence ?? [];

  const act = (action: 'approve' | 'reject' | 'relearn') =>
    run(action, a => a.screenerRuleAction(id, action), {
      success: action === 'approve' ? 'Rule approved' : action === 'reject' ? 'Rule rejected' : 'Re-learning queued',
      invalidate: refresh,
    });

  return (
    <Screen
      header={
        <AppHeader
          back
          code="TSR"
          title={r ? r.dept_name || r.dept_key : 'Rule'}
          right={r ? <IconButton icon={Pencil} label="Edit rule" onPress={() => setEditing(true)} /> : undefined}
        />
      }
    >
      {!r ? (
        <QueryState what="the rule" loading={data.isPending} error={data.error} onRetry={() => data.refetch()} />
      ) : (
        <>
          <Card>
            <View style={styles.head}>
              <Txt variant="heading" style={styles.flex}>
                {workTypeLabel(r.work_type)}
              </Txt>
              <StatusPill tone={RULE_TONE[r.status] ?? 'neutral'} label={r.status} />
            </View>
            {r.status === 'changed' && r.replaces_id ? (
              <Txt variant="small" color="warn">
                Differs from the approved rule #{r.replaces_id}
              </Txt>
            ) : null}
            <KeyValue label="Similar works" value={tiersText(r.similar?.tiers)} />
            <KeyValue label="Turnover" value={turnoverText(r)} />
            <KeyValue label="Also matches" value={r.dept_pattern || '—'} />
            <KeyValue label="Samples" value={`${r.agree || 0} of ${r.samples || 0} agree`} />
            {r.approved_by ? <KeyValue label="Approved by" value={r.approved_by} /> : null}
            <KeyValue label="Updated" value={fmtDateTime(fromSecs(r.updated_at))} />
            {r.note ? (
              <Txt variant="small" color="ink2" style={styles.note}>
                {r.note}
              </Txt>
            ) : null}
          </Card>

          <View style={styles.actions}>
            {r.status !== 'approved' ? (
              <Button label="Approve" icon={Check} variant="primary" busy={busy === 'approve'} onPress={() => act('approve')} />
            ) : null}
            {r.status !== 'rejected' ? (
              <Button label="Reject" icon={X} busy={busy === 'reject'} onPress={() => act('reject')} />
            ) : null}
            <Button label="Re-learn" icon={RotateCcw} busy={busy === 'relearn'} onPress={() => act('relearn')} />
            <IconButton icon={Trash2} label="Delete rule" tone="danger" onPress={() => setDeleting(true)} />
          </View>

          <Section title="Evidence" meta={`${evidence.length} sample${evidence.length === 1 ? '' : 's'}`}>
            {evidence.length === 0 ? (
              <Txt variant="small" color="ink3">
                No evidence (added by hand).
              </Txt>
            ) : (
              evidence.map((ev, i) => (
                <View
                  key={ev.id}
                  style={[styles.ev, i > 0 && { borderTopWidth: 1, borderTopColor: t.colors.hairSoft }]}
                >
                  <Txt variant="bodyStrong">
                    {ev.tender_db_id ? `Tender #${ev.tender_db_id}` : 'Uploaded documents'} · {crore(ev.value_cr)}
                  </Txt>
                  <Txt variant="mono">
                    {tiersText(ev.tiers)} · {turnoverText({ turnover: ev.turnover })}
                  </Txt>
                  {(ev.criteria || [])
                    .filter(x => /similar|turnover/i.test(`${x.metric} ${x.subject} ${x.requirement}`))
                    .slice(0, 6)
                    .map((x, n) => (
                      <Txt key={n} variant="small" color="ink2">
                        • {x.requirement || x.subject || x.metric}
                      </Txt>
                    ))}
                  {(ev.criteria_pages || []).length ? (
                    <Txt variant="monoSmall" color="ink3">
                      from {ev.criteria_pages.map(p => `${p.file} p${p.start_page}-${p.end_page}`).join('; ')}
                    </Txt>
                  ) : null}
                  {ev.source_model ? (
                    <Txt variant="monoSmall" color="ink3">
                      read by {ev.source_model}
                    </Txt>
                  ) : null}
                  {ev.notes ? (
                    <Txt variant="small" color="ink3">
                      {ev.notes}
                    </Txt>
                  ) : null}
                </View>
              ))
            )}
          </Section>

          <EditRuleSheet
            visible={editing}
            rule={r}
            workTypes={screener.data?.work_types ?? (Object.keys(WT_LABEL) as WorkType[])}
            busy={busy === 'save'}
            onSave={async input => {
              const ok = await run('save', a => a.saveScreenerRule(id, input), {
                success: 'Rule saved',
                invalidate: refresh,
              });
              if (ok !== undefined) setEditing(false);
            }}
            onClose={() => setEditing(false)}
          />
          <ConfirmSheet
            visible={deleting}
            title="Delete this rule?"
            message="Tenders it covered go back to “check rules” until another rule is approved."
            confirmLabel={busy === 'delete' ? 'Deleting…' : 'Delete'}
            danger
            onConfirm={async () => {
              const ok = await run('delete', a => a.deleteScreenerRule(id), {
                success: 'Rule deleted',
                invalidate: ['screenerRules'],
              });
              setDeleting(false);
              if (ok !== undefined) navigation.goBack();
            }}
            onClose={() => setDeleting(false)}
          />
        </>
      )}
    </Screen>
  );
}

function EditRuleSheet({
  visible,
  rule,
  workTypes,
  busy,
  onSave,
  onClose,
}: {
  visible: boolean;
  rule: ScreenerRule;
  workTypes: WorkType[];
  busy: boolean;
  onSave: (input: RuleInput) => void;
  onClose: () => void;
}) {
  const tv = rule.turnover || {};
  const [dept, setDept] = useState(rule.dept_name || '');
  const [pattern, setPattern] = useState(rule.dept_pattern || '');
  const [workType, setWorkType] = useState<WorkType>(rule.work_type);
  const [tiers, setTiers] = useState(tiersInput(rule.similar?.tiers));
  const [basis, setBasis] = useState<Basis>(tv.basis || 'none');
  const [pct, setPct] = useState(String(tv.pct ?? 30));
  const [amount, setAmount] = useState(String(tv.amount_cr ?? 0));
  const [years, setYears] = useState(String(tv.years ?? 5));

  const save = () =>
    onSave({
      dept_name: dept.trim(),
      dept_pattern: pattern.trim(),
      work_type: workType,
      similar: { tiers: parseTiers(tiers) },
      turnover:
        basis === 'none'
          ? {}
          : basis === 'fixed'
          ? { basis, amount_cr: Number(amount) || 0, years: Number(years) || 5, pct: 0 }
          : { basis, pct: Number(pct) || 0, years: Number(years) || 5, amount_cr: 0 },
      note: rule.note || '',
    });

  return (
    <Sheet visible={visible} onClose={onClose} title="Edit rule">
      <ScrollView style={styles.sheetScroll} contentContainerStyle={styles.sheetBody} keyboardShouldPersistTaps="handled">
        <TextField label="Department" value={dept} onChangeText={setDept} />
        <TextField
          label="Also matches (comma separated)"
          value={pattern}
          onChangeText={setPattern}
          placeholder="BMC, Municipal Corporation of Greater Mumbai"
        />
        <Txt variant="label">Work type</Txt>
        <FilterChips<WorkType>
          value={workType}
          onChange={setWorkType}
          options={workTypes.map(w => ({ value: w, label: WT_LABEL[w] ?? w }))}
        />
        <TextField
          label="Similar works (count × %)"
          value={tiers}
          onChangeText={setTiers}
          placeholder="1x60, 2x40, 3x30"
          mono
        />
        <Txt variant="label">Turnover basis</Txt>
        <SegmentedControl<Basis>
          value={basis}
          onChange={setBasis}
          options={[
            { value: 'avg', label: 'Average' },
            { value: 'total', label: 'Total' },
            { value: 'fixed', label: 'Fixed' },
            { value: 'none', label: 'None' },
          ]}
        />
        {basis === 'none' ? null : (
          <View style={styles.pair}>
            <View style={styles.flex}>
              {basis === 'fixed' ? (
                <TextField label="Amount" value={amount} onChangeText={setAmount} suffix="₹ Cr" keyboardType="decimal-pad" compact />
              ) : (
                <TextField label="Of value" value={pct} onChangeText={setPct} suffix="%" keyboardType="decimal-pad" compact />
              )}
            </View>
            <View style={styles.flex}>
              <TextField label="Years" value={years} onChangeText={setYears} keyboardType="number-pad" compact />
            </View>
          </View>
        )}
        <Button label="Save rule" variant="primary" block busy={busy} disabled={!dept.trim()} onPress={save} />
      </ScrollView>
    </Sheet>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  head: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 6 },
  note: { marginTop: 8 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8 },
  ev: { paddingVertical: 10, gap: 3 },
  pair: { flexDirection: 'row', gap: 10 },
  sheetScroll: { maxHeight: 600 },
  sheetBody: { padding: 16, gap: 10 },
});
