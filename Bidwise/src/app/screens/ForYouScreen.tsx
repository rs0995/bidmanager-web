import React, { useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { useNavigation } from '@react-navigation/native';
import type { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { ChevronLeft, EyeOff, RotateCcw, Settings2 } from 'lucide-react-native';
import {
  Card,
  IconButton,
  PageTitle,
  Screen,
  Segmented,
  useToast,
} from '../../components/ui';
import { useBidAgent } from '../../data/bidAgent';
import {
  crores,
  ForYouItem,
  VERDICT_LABELS,
  WORK_TYPE_LABELS,
} from '../../lib/screener';
import { fonts, useTheme } from '../../theme';
import type { RootStackParamList } from '../navigation/types';

type Nav = NativeStackNavigationProp<RootStackParamList, 'ForYou'>;
type View_ = 'match' | 'check' | 'all';
const VERDICTS: Record<View_, string[]> = {
  match: ['eligible', 'borderline'],
  check: ['check_rules', 'check_limits', 'value_unknown'],
  all: [
    'eligible',
    'borderline',
    'check_rules',
    'check_limits',
    'value_unknown',
    'not_eligible',
  ],
};

/** Tenders the Tender Screener picked: verdict, reasons, and a way to hide one. */
export function ForYouScreen() {
  const t = useTheme();
  const toast = useToast();
  const navigation = useNavigation<Nav>();
  const [view, setView] = useState<View_>('match');
  const [hidden, setHidden] = useState(false);
  const fy = useBidAgent().useForYou(VERDICTS[view], hidden);

  return (
    <Screen>
      <View style={styles.head}>
        <IconButton label="Back" onPress={() => navigation.goBack()}>
          <ChevronLeft size={22} color={t.colors.ink} />
        </IconButton>
        <View style={styles.flex} />
        <IconButton
          label="Interests and limits"
          onPress={() => navigation.navigate('ScreenerSettings')}
        >
          <Settings2 size={20} color={t.colors.ink} />
        </IconButton>
      </View>
      <PageTitle sub="Picked by the department rules and your organisation's limits. No documents are read.">
        Tenders for you
      </PageTitle>
      <Segmented<View_>
        value={view}
        onChange={setView}
        options={[
          { value: 'match', label: 'For you' },
          { value: 'check', label: 'To check' },
          { value: 'all', label: 'All' },
        ]}
        style={styles.seg}
      />
      {!fy.enabled && !fy.loading ? (
        <Text style={[styles.note, { color: t.colors.muted }]}>
          The Tender Screener is switched off on the server.
        </Text>
      ) : fy.loading ? (
        <ActivityIndicator color={t.colors.accent} style={styles.pad} />
      ) : fy.error ? (
        <Text style={[styles.note, { color: t.colors.crit }]}>{fy.error}</Text>
      ) : !fy.items.length ? (
        <Text style={[styles.note, { color: t.colors.muted }]}>
          Nothing here yet. Check your interests and Our limits (top right).
        </Text>
      ) : (
        fy.items.map(it => (
          <Item
            key={it.tender_db_id}
            it={it}
            onOpen={() =>
              navigation.navigate('TenderDetail', { id: String(it.id) })
            }
            onHide={() =>
              fy
                .dismiss(it, !!it.dismissed)
                .catch(e => toast.show((e as Error).message))
            }
          />
        ))
      )}
      <Pressable
        accessibilityRole="button"
        onPress={() => setHidden(h => !h)}
        hitSlop={8}
        style={styles.hiddenToggle}
      >
        <Text style={[styles.link, { color: t.colors.accentInk }]}>
          {hidden ? 'Hide hidden tenders' : 'Show hidden tenders'}
        </Text>
      </Pressable>
    </Screen>
  );
}

function Item({
  it,
  onOpen,
  onHide,
}: {
  it: ForYouItem;
  onOpen: () => void;
  onHide: () => void;
}) {
  const t = useTheme();
  const tone =
    it.verdict === 'eligible'
      ? { fg: t.colors.good, bg: t.colors.goodWash }
      : it.verdict === 'borderline'
      ? { fg: t.colors.warn, bg: t.colors.warnWash }
      : it.verdict === 'not_eligible'
      ? { fg: t.colors.crit, bg: t.colors.critWash }
      : { fg: t.colors.accent, bg: t.colors.accentWash };
  return (
    <Card
      padding={14}
      radius="lg"
      elevation="sm"
      style={[styles.item, it.dismissed ? styles.dim : null]}
    >
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`Open ${it.title}`}
        onPress={onOpen}
      >
        <View style={styles.row}>
          <View style={[styles.chip, { backgroundColor: tone.bg }]}>
            <Text style={[styles.chipText, { color: tone.fg }]}>
              {VERDICT_LABELS[it.verdict] ?? it.verdict}
            </Text>
          </View>
          <Text style={[styles.value, { color: t.colors.ink }]}>
            {crores(it.value_cr)}
          </Text>
        </View>
        <Text style={[styles.title, { color: t.colors.ink }]}>{it.title}</Text>
        <Text
          numberOfLines={1}
          style={[styles.meta, { color: t.colors.muted }]}
        >
          {it.tender_id} · {(it.organization || '').split('||')[0]} ·{' '}
          {WORK_TYPE_LABELS[it.work_type] ?? it.work_type}
          {it.work_type_source === 'guessed' ? ' (guessed)' : ''}
        </Text>
        {it.reasons.slice(0, 3).map((r, i) => (
          <Text key={i} style={[styles.reason, { color: t.colors.inkSoft }]}>
            • {r}
          </Text>
        ))}
      </Pressable>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={it.dismissed ? 'Show again' : 'Hide'}
        onPress={onHide}
        hitSlop={8}
        style={styles.hide}
      >
        {it.dismissed ? (
          <RotateCcw size={13} color={t.colors.muted} />
        ) : (
          <EyeOff size={13} color={t.colors.muted} />
        )}
        <Text style={[styles.hideText, { color: t.colors.muted }]}>
          {it.dismissed ? 'Show again' : 'Hide'}
        </Text>
      </Pressable>
    </Card>
  );
}

const styles = StyleSheet.create({
  head: { marginTop: 4, marginBottom: 14, flexDirection: 'row' },
  flex: { flex: 1 },
  seg: { marginBottom: 14 },
  note: {
    fontFamily: fonts.regular,
    fontSize: 13,
    marginTop: 8,
    lineHeight: 19,
  },
  pad: { padding: 16 },
  item: { marginBottom: 10 },
  dim: { opacity: 0.6 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 6,
  },
  chip: { borderRadius: 10, paddingHorizontal: 8, paddingVertical: 3 },
  chipText: { fontFamily: fonts.semibold, fontSize: 11 },
  value: { fontFamily: fonts.semibold, fontSize: 13 },
  title: { fontFamily: fonts.medium, fontSize: 14, lineHeight: 19 },
  meta: {
    fontFamily: fonts.regular,
    fontSize: 11.5,
    marginTop: 3,
    marginBottom: 6,
  },
  reason: { fontFamily: fonts.regular, fontSize: 12, lineHeight: 17 },
  hide: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    marginTop: 8,
    alignSelf: 'flex-start',
  },
  hideText: { fontFamily: fonts.medium, fontSize: 12 },
  hiddenToggle: { alignSelf: 'center', marginVertical: 12 },
  link: { fontFamily: fonts.semibold, fontSize: 13 },
});
