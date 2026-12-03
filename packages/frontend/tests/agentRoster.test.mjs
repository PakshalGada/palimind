import test from 'node:test';
import assert from 'node:assert/strict';
import { activeRosterAgents, hiddenRosterAgents } from '../src/features/agents/rosterStore.ts';

const agent = (id, extra = {}) => ({
  id,
  name: id,
  display_name: id,
  enabled: true,
  ...extra,
});

test('roster keeps disabled agents visible but separates hidden ones', () => {
  const all = [
    agent('active'),
    agent('disabled', { enabled: false }),
    agent('hidden', { hidden_at: '2026-12-01T00:00:00Z' }),
  ];
  assert.deepEqual(activeRosterAgents(all).map((item) => item.id), ['active', 'disabled']);
  assert.deepEqual(hiddenRosterAgents(all).map((item) => item.id), ['hidden']);
});
