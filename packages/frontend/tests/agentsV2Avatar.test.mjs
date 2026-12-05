import test from 'node:test';
import assert from 'node:assert/strict';
import {
  botStateForV2,
  configFromV2Avatar,
  legacyAvatarToV2,
  v2AvatarFromConfig,
} from '../src/bots/config.ts';

test('v2 avatar dict round-trips a bot config', () => {
  const stored = v2AvatarFromConfig({ type: 'cat', color: '#ff8a65', hat: 'party' });
  assert.deepEqual(stored, {
    kind: 'bot',
    type: 'bot',
    config: { type: 'cat', color: '#ff8a65', hat: 'party' },
    upload: '',
  });
  const resolved = configFromV2Avatar(stored);
  assert.equal(resolved.kind, 'bot');
  assert.deepEqual(resolved.config, { type: 'cat', color: '#ff8a65', hat: 'party' });
  assert.equal(resolved.upload, '');
});

test('legacy avatar fields bridge into the v2 dict', () => {
  const stored = legacyAvatarToV2({
    avatar_type: 'upload',
    avatar_upload: 'https://example.test/me.png',
    avatar_config: { type: 'ghost' },
  });
  assert.equal(stored.kind, 'upload');
  assert.equal(stored.upload, 'https://example.test/me.png');
  assert.deepEqual(stored.config, { type: 'ghost' });
  const resolved = configFromV2Avatar(stored);
  assert.equal(resolved.kind, 'upload');
  assert.equal(resolved.upload, 'https://example.test/me.png');
});

test('older flat avatar shapes still resolve a BotType', () => {
  const resolved = configFromV2Avatar({ type: 'droid', glasses: 'round' });
  assert.equal(resolved.kind, 'bot');
  assert.equal(resolved.config.type, 'droid');
  assert.equal(resolved.config.glasses, 'round');
});

test('the default v2 avatar stays a default bot', () => {
  const resolved = configFromV2Avatar({ type: 'bot' });
  assert.equal(resolved.kind, 'bot');
  assert.deepEqual(resolved.config, {});
});

test('v2 status maps onto the bot animation states', () => {
  assert.equal(botStateForV2('working'), 'working');
  assert.equal(botStateForV2('waiting'), 'waiting');
  assert.equal(botStateForV2('paused'), 'sleeping');
  assert.equal(botStateForV2('disabled'), 'sleeping');
  assert.equal(botStateForV2('idle'), 'default');
  assert.equal(botStateForV2('scheduled'), 'default');
  assert.equal(botStateForV2('error'), 'default');
  assert.equal(botStateForV2(undefined), 'default');
});
