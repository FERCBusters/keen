// An event range on a story is summed up in one line: how many of its events
// the reader may see, and the Events page filters it keeps.
import test from 'node:test';
import assert from 'node:assert/strict';
import { rangeSummary } from '../public/pages/story-range.js';

test('a range names its count and every filter it keeps', () => {
  assert.equal(
    rangeSummary({
      event_count: 412,
      filters: {
        source: 'github,okta',
        control: 'A.5.15',
        clause: '4.1',
        rule: 'r1',
        f: ['summary:contains:deploy', 'actor:equals:bot'],
        unmapped: true,
      },
    }),
    '412 events · source github,okta · control A.5.15 · clause 4.1 · mapping rule r1 · 2 text filters · unmapped only',
  );
});

test('a range with one event, one text filter or no filters reads in the singular', () => {
  assert.equal(
    rangeSummary({ event_count: 1, filters: { f: ['summary:contains:x'] } }),
    '1 event · 1 text filter',
  );
  assert.equal(rangeSummary({ event_count: 0, filters: {} }), '0 events');
  assert.equal(rangeSummary({ event_count: 3 }), '3 events');
});

test('a range a regular expression filters is left uncounted', () => {
  assert.equal(
    rangeSummary({ event_count: null, filters: { f: 'not-a-list' } }),
    'not counted: a regular expression filters it',
  );
});
