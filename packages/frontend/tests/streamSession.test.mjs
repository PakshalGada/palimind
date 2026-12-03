import test from 'node:test';
import assert from 'node:assert/strict';
import { streamBelongsTo, streamReducer } from '../src/stream/reducer.ts';
import { initialStreamState } from '../src/stream/types.ts';

const start = (sessionId) =>
  streamReducer(initialStreamState, { type: 'start', userText: 'hi', sessionId });

test('regenerate turns suppress the duplicate user echo', () => {
  const state = streamReducer(initialStreamState, {
    type: 'start',
    userText: 'q',
    sessionId: 'abc',
    suppressUserEcho: true,
  });
  assert.equal(state.suppressUserEcho, true);
  assert.equal(start('abc').suppressUserEcho, false);
  const next = streamReducer(state, { type: 'start', userText: 'next', sessionId: 'abc' });
  assert.equal(next.suppressUserEcho, false);
});

test('a new-chat stream adopts the session id the server reports', () => {
  const s0 = start(null);
  assert.equal(s0.sessionId, null);
  const s1 = streamReducer(s0, { type: 'setSession', sessionId: 'abc' });
  assert.equal(s1.sessionId, 'abc');
  assert.ok(s1.revision > s0.revision);
});

test('a bound stream never moves to another session', () => {
  const s0 = start('xyz');
  assert.equal(streamReducer(s0, { type: 'setSession', sessionId: 'abc' }), s0);
});

test('setSession is ignored when idle', () => {
  assert.equal(
    streamReducer(initialStreamState, { type: 'setSession', sessionId: 'abc' }),
    initialStreamState,
  );
});

test('the live turn renders only in its own session', () => {
  const pending = start(null);
  // Before the session event: only the "no session" view it started from.
  assert.equal(streamBelongsTo(pending, null), true);
  assert.equal(streamBelongsTo(pending, 'other'), false);

  const bound = streamReducer(pending, { type: 'setSession', sessionId: 'abc' });
  assert.equal(streamBelongsTo(bound, 'abc'), true);
  assert.equal(streamBelongsTo(bound, 'other'), false);
  assert.equal(streamBelongsTo(bound, null), false);

  assert.equal(streamBelongsTo(initialStreamState, null), false);
  // Finished turns (awaiting the refresh) still belong to their session.
  const done = streamReducer(bound, { type: 'finish', status: 'done' });
  assert.equal(streamBelongsTo(done, 'abc'), true);
});

test('usage, suggestions and escalation survive the stream reducer', () => {
  let state = start('abc');
  state = streamReducer(state, {
    type: 'setUsage',
    usage: { prompt_tokens: 1200, completion_tokens: 800, estimated_cost_usd: 0 },
  });
  state = streamReducer(state, {
    type: 'setSuggestions',
    suggestions: ['What changed?', 'Write a brief'],
  });
  state = streamReducer(state, {
    type: 'setEscalation',
    escalation: 'Escalated to strong-model',
  });
  state = streamReducer(state, { type: 'setActivity', label: 'Reading files' });
  state = streamReducer(state, {
    type: 'setModelNotice',
    notice: {
      kind: 'missing_key',
      provider: 'opencode',
      model: 'grok-4.7',
      action: 'add-key',
      message: 'OpenCode is selected but no key is saved.',
    },
  });
  assert.equal(state.usage.prompt_tokens, 1200);
  assert.equal(state.usage.completion_tokens, 800);
  assert.deepEqual(state.suggestions, ['What changed?', 'Write a brief']);
  assert.equal(state.escalation, 'Escalated to strong-model');
  assert.equal(state.activityLabel, 'Reading files');
  assert.equal(state.modelNotice.action, 'add-key');
  // A new turn clears them.
  const fresh = streamReducer(state, { type: 'start', userText: 'next', sessionId: 'abc' });
  assert.equal(fresh.usage, null);
  assert.deepEqual(fresh.suggestions, []);
  assert.equal(fresh.escalation, null);
  assert.equal(fresh.activityLabel, null);
  assert.equal(fresh.modelNotice, null);
});

test('progress notes appear once and reset with the next turn', () => {
  let state = start('abc');
  state = streamReducer(state, { type: 'appendProgress', text: 'On it — checking the files.' });
  state = streamReducer(state, { type: 'appendProgress', text: 'On it — checking the files.' });
  state = streamReducer(state, { type: 'appendProgress', text: 'Found it. Writing it up.' });
  assert.deepEqual(state.progress, ['On it — checking the files.', 'Found it. Writing it up.']);

  const fresh = streamReducer(state, { type: 'start', userText: 'next', sessionId: 'abc' });
  assert.deepEqual(fresh.progress, []);
});

test('ask grounding metadata is stored and reset', () => {
  const meta = {
    grounded: true,
    instant: true,
    early_exit: true,
    cached: false,
    consulted: 2,
    total_files: 9,
    sources: [{ file: 'policy.md', title: 'Policy', section: 'Retention' }],
    passages: 3,
    confidence: 0.8,
    kind: 'lookup',
    model: 'm',
  };
  const timings = {
    retrieve_ms: 4,
    ttft_ms: 4,
    total_ms: 5,
    prompt_tokens: 0,
    output_tokens: 0,
    cached: false,
    kind: 'lookup',
    instant: true,
    early_exit: true,
    stages: {},
    model: 'm',
  };
  const withMeta = streamReducer(
    streamReducer(start('s1'), { type: 'setAskMeta', meta }),
    { type: 'setAskTimings', timings },
  );
  assert.deepEqual(withMeta.askMeta, meta);
  assert.deepEqual(withMeta.askTimings, timings);

  const reset = streamReducer(withMeta, { type: 'reset' });
  assert.equal(reset.askMeta, null);
  assert.equal(reset.askTimings, null);
});
