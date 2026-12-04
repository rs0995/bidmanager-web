import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { ChevronLeft } from 'lucide-react-native';
import {
  Button,
  Card,
  IconButton,
  PageTitle,
  Screen,
  Segmented,
  useSurface,
  useToast,
} from '../../components/ui';
import { useBidAgent } from '../../data/bidAgent';
import type { ScreenerSettings } from '../../data/screener';
import {
  ScreenerLimits,
  tiersText,
  turnoverText,
  WORK_TYPE_LABELS,
  WORK_TYPES,
} from '../../lib/screener';
import { fonts, useTheme } from '../../theme';

type Tab = 'interests' | 'limits' | 'rules';

/** "Tenders for you" settings: my interests, our limits (org admins), the rulebook. */
export function ScreenerSettingsScreen() {
  const t = useTheme();
  const navigation = useNavigation();
  const s = useBidAgent().useScreenerSettings();
  const [tab, setTab] = useState<Tab>('interests');
  return (
    <Screen>
      <View style={styles.head}>
        <IconButton label="Back" onPress={() => navigation.goBack()}>
          <ChevronLeft size={22} color={t.colors.ink} />
        </IconButton>
      </View>
      <PageTitle sub="What you want to see, and what your organisation qualifies for.">
        Tenders for you
      </PageTitle>
      <Segmented<Tab>
        value={tab}
        onChange={setTab}
        options={[
          { value: 'interests', label: 'Interests' },
          { value: 'limits', label: 'Our limits' },
          { value: 'rules', label: 'Rules' },
        ]}
        style={styles.seg}
      />
      {s.loading ? (
        <ActivityIndicator color={t.colors.accent} style={styles.pad} />
      ) : s.error ? (
        <Text style={[styles.note, { color: t.colors.crit }]}>{s.error}</Text>
      ) : tab === 'interests' ? (
        <Interests s={s} />
      ) : tab === 'limits' ? (
        <Limits s={s} />
      ) : (
        <Rules s={s} />
      )}
    </Screen>
  );
}

const csv = (a?: string[]) => (a ?? []).join(', ');
const fromCsv = (v: string) =>
  v
    .split(',')
    .map(x => x.trim())
    .filter(Boolean);
const num = (v: string) => (v.trim() === '' ? null : Number(v));

function Box({
  label,
  value,
  onChange,
  placeholder,
  multiline,
  editable = true,
  numeric,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  multiline?: boolean;
  editable?: boolean;
  numeric?: boolean;
}) {
  const t = useTheme();
  const surface = useSurface();
  return (
    <View style={styles.field}>
      <Text style={[styles.label, { color: t.colors.muted }]}>{label}</Text>
      <TextInput
        accessibilityLabel={label}
        value={value}
        onChangeText={onChange}
        placeholder={placeholder}
        placeholderTextColor={t.colors.muted}
        multiline={multiline}
        editable={editable}
        keyboardType={numeric ? 'decimal-pad' : 'default'}
        style={[
          styles.input,
          multiline && styles.multi,
          surface,
          { color: t.colors.ink },
        ]}
      />
    </View>
  );
}

function Interests({ s }: { s: ScreenerSettings }) {
  const t = useTheme();
  const toast = useToast();
  const [f, setF] = useState(() => ({
    min: s.filters.value_min_cr != null ? String(s.filters.value_min_cr) : '',
    max: s.filters.value_max_cr != null ? String(s.filters.value_max_cr) : '',
    types: s.filters.work_types ?? [],
    locations: csv(s.filters.locations),
    include: csv(s.filters.departments_include),
    exclude: csv(s.filters.departments_exclude),
    text: s.instructions,
  }));
  const [saving, setSaving] = useState(false);
  const toggle = (w: string) =>
    setF(o => ({
      ...o,
      types: o.types.includes(w)
        ? o.types.filter(x => x !== w)
        : [...o.types, w],
    }));
  return (
    <Card padding={16} radius="lg" elevation="sm">
      <View style={styles.pair}>
        <Box
          label="Minimum value (₹ Cr)"
          value={f.min}
          onChange={v => setF(o => ({ ...o, min: v }))}
          numeric
        />
        <Box
          label="Maximum value (₹ Cr)"
          value={f.max}
          onChange={v => setF(o => ({ ...o, max: v }))}
          numeric
        />
      </View>
      <Text style={[styles.label, { color: t.colors.muted }]}>
        Work types (none = all)
      </Text>
      <View style={styles.chips}>
        {WORK_TYPES.map(w => {
          const on = f.types.includes(w);
          return (
            <Pressable
              key={w}
              accessibilityRole="button"
              accessibilityState={{ selected: on }}
              onPress={() => toggle(w)}
              style={[
                styles.chip,
                {
                  borderColor: on ? t.colors.accent : t.colors.hair,
                  backgroundColor: on ? t.colors.accentWash : 'transparent',
                },
              ]}
            >
              <Text
                style={[
                  styles.chipText,
                  { color: on ? t.colors.accentInk : t.colors.muted },
                ]}
              >
                {WORK_TYPE_LABELS[w]}
              </Text>
            </Pressable>
          );
        })}
      </View>
      <Box
        label="Locations (comma separated)"
        value={f.locations}
        onChange={v => setF(o => ({ ...o, locations: v }))}
        placeholder="Mumbai, Thane"
      />
      <Box
        label="Only these departments"
        value={f.include}
        onChange={v => setF(o => ({ ...o, include: v }))}
        placeholder="MMRDA, BMC"
      />
      <Box
        label="Never these departments"
        value={f.exclude}
        onChange={v => setF(o => ({ ...o, exclude: v }))}
      />
      <Box
        label="In your own words"
        value={f.text}
        onChange={v => setF(o => ({ ...o, text: v }))}
        placeholder="e.g. Metro station finishing and MMI works; no supply contracts."
        multiline
      />
      <Button
        label="Save"
        size="sm"
        loading={saving}
        onPress={() => {
          setSaving(true);
          s.savePrefs(
            {
              value_min_cr: num(f.min),
              value_max_cr: num(f.max),
              work_types: f.types,
              locations: fromCsv(f.locations),
              departments_include: fromCsv(f.include),
              departments_exclude: fromCsv(f.exclude),
            },
            f.text,
          )
            .then(() => toast.show('Interests saved.'))
            .catch(e => toast.show((e as Error).message))
            .finally(() => setSaving(false));
        }}
      />
    </Card>
  );
}

function Limits({ s }: { s: ScreenerSettings }) {
  const t = useTheme();
  const toast = useToast();
  const [l, setL] = useState<ScreenerLimits>(s.limits);
  const [saving, setSaving] = useState(false);
  useEffect(() => setL(s.limits), [s.limits]);
  const turn = (k: keyof NonNullable<ScreenerLimits['turnover']>, v: string) =>
    setL(o => ({ ...o, turnover: { ...(o.turnover ?? {}), [k]: num(v) } }));
  const work = (w: string, i: number, v: string) =>
    setL(o => {
      const arr = [...((o.works ?? {})[w] ?? [])];
      arr[i] = num(v) as number;
      return { ...o, works: { ...(o.works ?? {}), [w]: arr } };
    });
  const val = (n?: number | null) =>
    n == null || Number.isNaN(n) ? '' : String(n);
  return (
    <Card padding={16} radius="lg" elevation="sm">
      <Text style={[styles.body, { color: t.colors.muted }]}>
        In ₹ crore, shared by your organisation. The screener compares these
        with each department's rule.
      </Text>
      <View style={styles.pair}>
        <Box
          label="Avg turnover, 5 years"
          value={val(l.turnover?.avg_5y_cr)}
          onChange={v => turn('avg_5y_cr', v)}
          numeric
          editable={s.canEdit}
        />
        <Box
          label="Avg turnover, 3 years"
          value={val(l.turnover?.avg_3y_cr)}
          onChange={v => turn('avg_3y_cr', v)}
          numeric
          editable={s.canEdit}
        />
      </View>
      <View style={styles.pair}>
        <Box
          label="Total turnover, 5 years"
          value={val(l.turnover?.total_5y_cr)}
          onChange={v => turn('total_5y_cr', v)}
          numeric
          editable={s.canEdit}
        />
        <Box
          label="Total turnover, 3 years"
          value={val(l.turnover?.total_3y_cr)}
          onChange={v => turn('total_3y_cr', v)}
          numeric
          editable={s.canEdit}
        />
      </View>
      <Text style={[styles.h3, { color: t.colors.ink }]}>
        Largest completed works (₹ Cr)
      </Text>
      {WORK_TYPES.filter(w => w !== 'other').map(w => (
        <View key={w}>
          <Text style={[styles.label, { color: t.colors.muted }]}>
            {WORK_TYPE_LABELS[w]}: largest, 2nd, 3rd
          </Text>
          <View style={styles.triple}>
            {[0, 1, 2].map(i => (
              <TextInput
                key={i}
                accessibilityLabel={`${WORK_TYPE_LABELS[w]} work ${i + 1}`}
                value={val((l.works ?? {})[w]?.[i])}
                onChangeText={v => work(w, i, v)}
                editable={s.canEdit}
                keyboardType="decimal-pad"
                style={[
                  styles.input,
                  styles.third,
                  { color: t.colors.ink, borderColor: t.colors.hair },
                ]}
              />
            ))}
          </View>
        </View>
      ))}
      {s.canEdit ? (
        <Button
          label="Save limits"
          size="sm"
          loading={saving}
          onPress={() => {
            setSaving(true);
            const works = Object.fromEntries(
              Object.entries(l.works ?? {})
                .map(
                  ([w, a]) =>
                    [
                      w,
                      (a ?? [])
                        .filter(x => x != null && !Number.isNaN(x))
                        .sort((x, y) => y - x),
                    ] as const,
                )
                .filter(([, a]) => a.length),
            );
            s.saveLimits({ ...l, works })
              .then(() => toast.show('Limits saved.'))
              .catch(e => toast.show((e as Error).message))
              .finally(() => setSaving(false));
          }}
        />
      ) : (
        <Text style={[styles.note, { color: t.colors.muted }]}>
          Only your organisation's admins can change these.
        </Text>
      )}
    </Card>
  );
}

function Rules({ s }: { s: ScreenerSettings }) {
  const t = useTheme();
  const all = [
    ...s.overrides.map(r => ({ ...r, own: true })),
    ...s.rules.map(r => ({ ...r, own: false })),
  ];
  return (
    <Card padding={4} radius="lg" elevation="sm">
      {all.length ? (
        all.map((r, i) => (
          <View
            key={`${r.own}-${r.id}`}
            style={[
              styles.rule,
              i < all.length - 1 && {
                borderBottomWidth: StyleSheet.hairlineWidth,
                borderBottomColor: t.colors.hair,
              },
            ]}
          >
            <Text style={[styles.ruleTitle, { color: t.colors.ink }]}>
              {r.dept_name || r.dept_key} ·{' '}
              {WORK_TYPE_LABELS[r.work_type] ?? r.work_type}
              {r.own ? '  (our rule)' : ''}
            </Text>
            <Text style={[styles.ruleText, { color: t.colors.muted }]}>
              Similar works {tiersText(r)} · Turnover {turnoverText(r.turnover)}
              {r.own ? '' : ` · from ${r.samples} tenders`}
            </Text>
          </View>
        ))
      ) : (
        <Text style={[styles.note, styles.padText, { color: t.colors.muted }]}>
          No approved rules yet. They are learned from tender documents on the
          server.
        </Text>
      )}
    </Card>
  );
}

const styles = StyleSheet.create({
  head: { marginTop: 4, marginBottom: 14, flexDirection: 'row' },
  seg: { marginBottom: 14 },
  pad: { padding: 16 },
  note: { fontFamily: fonts.regular, fontSize: 12.5, marginTop: 8 },
  padText: { padding: 12 },
  body: {
    fontFamily: fonts.regular,
    fontSize: 12.5,
    lineHeight: 18,
    marginBottom: 8,
  },
  h3: {
    fontFamily: fonts.semibold,
    fontSize: 14,
    marginTop: 10,
    marginBottom: 4,
  },
  field: { flex: 1, marginBottom: 10 },
  label: { fontFamily: fonts.medium, fontSize: 11.5, marginBottom: 4 },
  input: {
    borderRadius: 12,
    borderWidth: 1,
    paddingHorizontal: 10,
    paddingVertical: 8,
    fontFamily: fonts.regular,
    fontSize: 14,
  },
  multi: { minHeight: 80, textAlignVertical: 'top' },
  pair: { flexDirection: 'row', gap: 10 },
  triple: { flexDirection: 'row', gap: 8, marginBottom: 8 },
  third: { flex: 1 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 12 },
  chip: {
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  chipText: { fontFamily: fonts.medium, fontSize: 12 },
  rule: { padding: 12 },
  ruleTitle: { fontFamily: fonts.medium, fontSize: 14 },
  ruleText: { fontFamily: fonts.regular, fontSize: 12, marginTop: 3 },
});
