import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { ChevronRight, Target } from 'lucide-react-native';
import { Card } from '../ui';
import { useBidAgent } from '../../data/bidAgent';
import { crores, ForYouItem } from '../../lib/screener';
import { fonts, useTheme } from '../../theme';

/**
 * "Tenders for you" on the Overview: tenders the server's Tender Screener picked by the
 * department rules and the organisation's limits. Hidden while the screener is off.
 */
export function ForYouCard({
  onOpen,
  onOpenItem,
}: {
  onOpen: () => void;
  onOpenItem: (it: ForYouItem) => void;
}) {
  const t = useTheme();
  const fy = useBidAgent().useForYou(['eligible', 'borderline']);
  if (!fy.enabled || fy.loading) return null;
  const eligible = fy.items.filter(i => i.verdict === 'eligible').length;
  const borderline = fy.items.length - eligible;
  return (
    <Card padding={14} radius="lg" elevation="sm" style={styles.card}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Open Tenders for you"
        onPress={onOpen}
        style={styles.head}
      >
        <View style={[styles.tile, { backgroundColor: t.colors.accentWash }]}>
          <Target size={16} color={t.colors.accent} />
        </View>
        <View style={styles.headText}>
          <Text style={[styles.kicker, { color: t.colors.muted }]}>
            TENDERS FOR YOU
          </Text>
          <Text style={[styles.count, { color: t.colors.ink }]}>
            {eligible} eligible{borderline ? ` · ${borderline} borderline` : ''}
          </Text>
        </View>
        <ChevronRight size={18} color={t.colors.muted} />
      </Pressable>
      {fy.items.length ? (
        fy.items.slice(0, 3).map(it => (
          <Pressable
            key={it.tender_db_id}
            accessibilityRole="button"
            accessibilityLabel={`Open ${it.title}`}
            onPress={() => onOpenItem(it)}
            style={[styles.row, { borderTopColor: t.colors.hair }]}
          >
            <View
              style={[
                styles.dot,
                {
                  backgroundColor:
                    it.verdict === 'eligible' ? t.colors.good : t.colors.warn,
                },
              ]}
            />
            <Text
              numberOfLines={1}
              style={[styles.title, { color: t.colors.ink }]}
            >
              {it.title}
            </Text>
            <Text style={[styles.value, { color: t.colors.muted }]}>
              {crores(it.value_cr)}
            </Text>
          </Pressable>
        ))
      ) : (
        <Text style={[styles.empty, { color: t.colors.muted }]}>
          Nothing new for you yet. Check your interests and Our limits.
        </Text>
      )}
    </Card>
  );
}

const styles = StyleSheet.create({
  card: { marginTop: 14 },
  head: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    marginBottom: 6,
  },
  tile: {
    width: 32,
    height: 32,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
  headText: { flex: 1 },
  kicker: { fontFamily: fonts.semibold, fontSize: 10.5, letterSpacing: 0.8 },
  count: { fontFamily: fonts.semibold, fontSize: 15, marginTop: 1 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingVertical: 9,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  dot: { width: 7, height: 7, borderRadius: 4 },
  title: { flex: 1, fontFamily: fonts.medium, fontSize: 13 },
  value: { fontFamily: fonts.regular, fontSize: 12 },
  empty: { fontFamily: fonts.regular, fontSize: 12.5, marginTop: 4 },
});
