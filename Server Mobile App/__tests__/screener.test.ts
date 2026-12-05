import { parseTiers, tiersInput, tiersText, turnoverText } from '../src/lib/screener';

test('similar-works tiers read and write like the desktop', () => {
  const tiers = parseTiers('1x60, 2×40 / 3*30, junk');
  expect(tiers).toEqual([
    { count: 1, pct: 60 },
    { count: 2, pct: 40 },
    { count: 3, pct: 30 },
  ]);
  expect(tiersText(tiers)).toBe('1×60% · 2×40% · 3×30%');
  expect(tiersInput(tiers)).toBe('1x60, 2x40, 3x30');
  expect(tiersText([])).toBe('—');
});

test('turnover text for each basis', () => {
  expect(turnoverText({ turnover: { basis: 'avg', pct: 30, years: 5 } })).toBe('Avg 5 yrs ≥ 30%');
  expect(turnoverText({ turnover: { basis: 'total', pct: 100, years: 3 } })).toBe('Total 3 yrs ≥ 100%');
  expect(turnoverText({ turnover: { basis: 'fixed', amount_cr: 2 } })).toBe('Fixed ₹2 Cr (avg 5 yrs)');
  expect(turnoverText({ turnover: {} })).toBe('—');
});
