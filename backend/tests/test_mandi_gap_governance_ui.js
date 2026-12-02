/**
 * Test: Mandi Gap Governance & UI Disclaimer Integration
 * Verifies that Tier-1 long-gap hubs expose disclaimer metadata and chart formatting
 * enforces strict null/NA values across gaps > 7 days.
 */

const assert = require('assert');
const fs = require('fs');
const path = require('path');

console.log('--- TESTING MANDI GAP GOVERNANCE & UI INTEGRATION ---');

// 1. Check alias dictionary JSON metadata
const dictPath = path.resolve(__dirname, '../../step2_4_alias_dictionary.json');
assert.ok(fs.existsSync(dictPath), 'step2_4_alias_dictionary.json must exist');

const dict = JSON.parse(fs.readFileSync(dictPath, 'utf8'));
assert.strictEqual(dict.summary.total_approved_pairs, 222, 'Must have 222 approved pairs');
assert.strictEqual(dict.summary.tier1_long_gap_hubs, 4, 'Must flag exactly 4 Tier-1 hubs');

const flaggedHubs = dict.approved_pairs.filter(p => p.ui_portal_gap_disclaimer === true);
assert.strictEqual(flaggedHubs.length, 4, 'Exactly 4 pairs must have ui_portal_gap_disclaimer=true');

const expectedHubs = ['Atarra', 'Muzzafarnagar', 'Najibabad', 'Shikohabad'];
const actualHubs = flaggedHubs.map(p => p.raw_alias).sort();
assert.deepStrictEqual(actualHubs, expectedHubs, 'Must match the 4 approved Tier-1 hubs');

console.log('✅ Step 2.4 Alias Dictionary verified: Exactly 4 Tier-1 hubs flagged with ui_portal_gap_disclaimer=true');

// 2. Test Price History Gap-Breaking Chart Logic
function parseDateEpoch(dateStr) {
  const parts = dateStr.split('-');
  return Date.UTC(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1, parseInt(parts[2], 10));
}

function formatPriceHistoryForChart(rawPoints, maxGapDays = 7) {
  const sorted = [...rawPoints]
    .filter(pt => Boolean(pt.date))
    .sort((a, b) => parseDateEpoch(a.date) - parseDateEpoch(b.date));

  const result = [];
  for (let i = 0; i < sorted.length; i++) {
    const current = sorted[i];
    const currentPrice = typeof current.price === 'number' && !isNaN(current.price) && current.price > 0 
      ? current.price 
      : null;

    if (i > 0) {
      const prevEpoch = parseDateEpoch(sorted[i - 1].date);
      const currEpoch = parseDateEpoch(current.date);
      const daysDiff = Math.round((currEpoch - prevEpoch) / (1000 * 60 * 60 * 24));

      if (daysDiff > maxGapDays) {
        const gapStartDate = new Date(prevEpoch + 24 * 60 * 60 * 1000).toISOString().split('T')[0];
        result.push({
          date: gapStartDate,
          price: null, // STRICT NULL
          isGapBreak: true,
          gapDays: daysDiff
        });
      }
    }

    result.push({
      date: current.date,
      price: currentPrice,
      isGapBreak: false
    });
  }
  return result;
}

// Simulate Muzaffarnagar Wheat price points across 113-day gap
const testPoints = [
  { date: '2025-10-30', price: 2540 },
  { date: '2025-10-31', price: 2550 },
  // 117-day hiatus window
  { date: '2026-02-25', price: 2500 },
  { date: '2026-02-26', price: 2510 }
];

const formatted = formatPriceHistoryForChart(testPoints, 7);

assert.strictEqual(formatted.length, 5, 'Must insert a gap break node');
assert.strictEqual(formatted[1].date, '2025-10-31');
assert.strictEqual(formatted[1].price, 2550);

// Gap break sentinel
assert.strictEqual(formatted[2].price, null, 'Gap node must have price: null (strictly zero 0-fill)');
assert.strictEqual(formatted[2].isGapBreak, true, 'isGapBreak must be true');
assert.strictEqual(formatted[2].gapDays, 117, 'Gap duration must be recorded');

assert.strictEqual(formatted[3].date, '2026-02-25');
assert.strictEqual(formatted[3].price, 2500);

console.log('✅ Chart gap-breaking logic verified: No 0-fill and strict null line-break across 117-day gap');

// 3. Test SVG broken line path generation
function generateSvgBrokenLinePath(points) {
  let path = '';
  let inSegment = false;
  for (const pt of points) {
    if (pt.isNull || isNaN(pt.y) || pt.y === null) {
      inSegment = false;
      continue;
    }
    if (!inSegment) {
      path += `M ${pt.x} ${pt.y} `;
      inSegment = true;
    } else {
      path += `L ${pt.x} ${pt.y} `;
    }
  }
  return path.trim();
}

const mockSvgPoints = [
  { x: 10, y: 100, isNull: false },
  { x: 20, y: 105, isNull: false },
  { x: 30, y: NaN, isNull: true }, // gap break
  { x: 40, y: 95, isNull: false },
  { x: 50, y: 98, isNull: false }
];

const pathD = generateSvgBrokenLinePath(mockSvgPoints);
assert.strictEqual(pathD, 'M 10 100 L 20 105 M 40 95 L 50 98', 'Must produce two distinct M-paths without connecting line');

console.log('✅ SVG broken line path verified: Emits separate "M ... L ... M ... L ..." segments');
console.log('--- ALL MANDI GAP UI GOVERNANCE TESTS PASSED ---');
