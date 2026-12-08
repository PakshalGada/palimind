import test from 'node:test';
import assert from 'node:assert/strict';
import { AGENT_PRESETS, agentPreset } from '../src/features/agents/v2/presets.ts';

test('agent starters are unique and complete', () => {
  assert.ok(AGENT_PRESETS.length >= 6);
  assert.equal(new Set(AGENT_PRESETS.map((preset) => preset.id)).size, AGENT_PRESETS.length);
  assert.equal(new Set(AGENT_PRESETS.map((preset) => preset.name)).size, AGENT_PRESETS.length);
  for (const preset of AGENT_PRESETS) {
    assert.ok(preset.name.trim());
    assert.ok(preset.role.trim());
    assert.ok(preset.copy.trim());
    assert.ok(preset.instructions.length > 200, `${preset.id} needs a real charter`);
    assert.ok(preset.avatar.type, `${preset.id} needs an avatar`);
    assert.ok(['ask', 'act'].includes(preset.autonomy));
  }
});

test('every agent starter uses a known tool pack', () => {
  const packs = new Set(['research', 'code', 'data', 'web', 'office', 'desktop', 'auto']);
  for (const preset of AGENT_PRESETS) {
    assert.ok(packs.has(preset.pack), `${preset.id} has unknown pack ${preset.pack}`);
  }
});

test('preset lookup returns the curated agent', () => {
  assert.equal(agentPreset('research')?.name, 'Nova');
  assert.equal(agentPreset('missing'), undefined);
});
