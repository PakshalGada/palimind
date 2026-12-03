import { useSyncExternalStore } from 'react';
import { agentsV2Api } from '../api/agentsApi';
import type {
  AgentEventV2,
  AgentStatusV2,
  AgentSummaryV2,
  AgentsRouteV2,
  LiveRunV2,
  LiveStepV2,
  MessageV2,
  NewAgentPayloadV2,
  ThreadV2,
} from '../types';

export interface AgentsV2Snapshot {
  agents: AgentSummaryV2[];
  loading: boolean;
  loaded: boolean;
  error: string | null;
  route: AgentsRouteV2;
  selectedAgentId: string | null;
  threads: Record<string, ThreadV2[]>;
  activeThread: Record<string, string>;
  messages: Record<string, MessageV2[]>;
  live: Record<string, LiveRunV2>;
  loadingThreads: Record<string, boolean>;
  creating: boolean;
  connected: boolean;
  newAgentOpen: boolean;
  newAgentPreset: string;
}

function currentRoute(): AgentsRouteV2 {
  if (typeof window === 'undefined') return { view: 'index', agentId: null };
  const value = window.location.hash.replace(/^#\/?/, '');
  const parts = value.split('/');
  if (parts[0] === 'agents' && parts[1] === 'agent' && parts[2]) {
    return { view: 'agent', agentId: parts[2] };
  }
  return { view: 'index', agentId: null };
}

const INITIAL: AgentsV2Snapshot = {
  agents: [],
  loading: false,
  loaded: false,
  error: null,
  route: currentRoute(),
  selectedAgentId: currentRoute().agentId,
  threads: {},
  activeThread: {},
  messages: {},
  live: {},
  loadingThreads: {},
  creating: false,
  connected: false,
  newAgentOpen: false,
  newAgentPreset: '',
};

let snapshot: AgentsV2Snapshot = INITIAL;
const listeners = new Set<() => void>();

function emit(patch: Partial<AgentsV2Snapshot>): void {
  snapshot = { ...snapshot, ...patch };
  for (const listener of listeners) listener();
}

function errorText(reason: unknown): string {
  return reason instanceof Error ? reason.message : 'Something went wrong.';
}

function updateAgent(agentId: string, patch: Partial<AgentSummaryV2>): void {
  emit({
    agents: snapshot.agents.map((agent) =>
      agent.id === agentId ? { ...agent, ...patch } : agent,
    ),
  });
}

function setAgentStatus(agentId: string, status: AgentStatusV2): void {
  updateAgent(agentId, { status });
}

// ── subscription ─────────────────────────────────────────────────────────

export function subscribeAgentsV2(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getAgentsV2Snapshot(): AgentsV2Snapshot {
  return snapshot;
}

export function useAgentsV2(): AgentsV2Snapshot {
  return useSyncExternalStore(subscribeAgentsV2, getAgentsV2Snapshot, getAgentsV2Snapshot);
}

export function useSelectedAgent(): AgentSummaryV2 | null {
  const state = useAgentsV2();
  return state.agents.find((agent) => agent.id === state.selectedAgentId) ?? null;
}

// ── loading ──────────────────────────────────────────────────────────────

export async function refreshAgents(): Promise<void> {
  emit({ loading: !snapshot.loaded, error: null });
  try {
    const data = await agentsV2Api.listAgents();
    const agents = data.agents || [];
    const selected = snapshot.selectedAgentId;
    emit({
      agents,
      loading: false,
      loaded: true,
      selectedAgentId: selected && agents.some((agent) => agent.id === selected) ? selected : null,
    });
  } catch (reason) {
    emit({ loading: false, loaded: true, error: errorText(reason) });
  }
}

export async function ensureAgentsLoaded(): Promise<void> {
  if (snapshot.loaded || snapshot.loading) return;
  await refreshAgents();
}

export async function loadThreads(agentId: string): Promise<void> {
  try {
    const data = await agentsV2Api.listThreads(agentId);
    const threads = data.threads || [];
    const current = snapshot.activeThread[agentId];
    const active = threads.some((thread) => thread.id === current)
      ? current
      : threads[0]?.id ?? '';
    emit({
      threads: { ...snapshot.threads, [agentId]: threads },
      activeThread: { ...snapshot.activeThread, [agentId]: active },
    });
    if (active) await loadMessages(active);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function loadMessages(threadId: string): Promise<void> {
  if (snapshot.loadingThreads[threadId]) return;
  emit({ loadingThreads: { ...snapshot.loadingThreads, [threadId]: true } });
  try {
    const data = await agentsV2Api.listMessages(threadId);
    emit({
      messages: { ...snapshot.messages, [threadId]: data.messages || [] },
      loadingThreads: { ...snapshot.loadingThreads, [threadId]: false },
    });
  } catch (reason) {
    emit({
      error: errorText(reason),
      loadingThreads: { ...snapshot.loadingThreads, [threadId]: false },
    });
  }
}

// ── navigation ───────────────────────────────────────────────────────────

function applyRoute(route: AgentsRouteV2): void {
  emit({ route, selectedAgentId: route.view === 'agent' ? route.agentId : null });
}

export function navigate(route: AgentsRouteV2): void {
  applyRoute(route);
  if (typeof window !== 'undefined') {
    const hash = route.view === 'agent' && route.agentId ? `#agents/agent/${route.agentId}` : '#agents';
    if (window.location.hash !== hash) window.location.hash = hash;
  }
}

export async function selectAgent(agentId: string): Promise<void> {
  navigate({ view: 'agent', agentId });
  if (!snapshot.threads[agentId]) await loadThreads(agentId);
}

export function openIndex(): void {
  navigate({ view: 'index', agentId: null });
}

export function openNewAgent(preset = ''): void {
  emit({ newAgentOpen: true, newAgentPreset: preset });
}

export function closeNewAgent(): void {
  emit({ newAgentOpen: false, newAgentPreset: '' });
}

export async function openThread(agentId: string, threadId: string): Promise<void> {
  emit({ activeThread: { ...snapshot.activeThread, [agentId]: threadId } });
  await loadMessages(threadId);
}

export async function newThread(agentId: string): Promise<ThreadV2 | null> {
  try {
    const data = await agentsV2Api.createThread(agentId);
    const threads = [data.thread, ...(snapshot.threads[agentId] || [])];
    emit({
      threads: { ...snapshot.threads, [agentId]: threads },
      activeThread: { ...snapshot.activeThread, [agentId]: data.thread.id },
      messages: { ...snapshot.messages, [data.thread.id]: [] },
    });
    return data.thread;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

// ── mutations ────────────────────────────────────────────────────────────

export async function createAgent(payload: NewAgentPayloadV2): Promise<AgentSummaryV2 | null> {
  emit({ creating: true, error: null });
  try {
    const data = await agentsV2Api.createAgent(payload);
    await refreshAgents();
    const created = snapshot.agents.find((agent) => agent.id === data.agent.id);
    emit({ creating: false, newAgentOpen: false, newAgentPreset: '' });
    if (created) await selectAgent(created.id);
    return created ?? null;
  } catch (reason) {
    emit({ creating: false, error: errorText(reason) });
    return null;
  }
}

export async function archiveAgent(agentId: string): Promise<void> {
  try {
    await agentsV2Api.archiveAgent(agentId);
    if (snapshot.selectedAgentId === agentId) openIndex();
    await refreshAgents();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

function localMessage(threadId: string, text: string): MessageV2 {
  return {
    id: `local_${Date.now().toString(36)}`,
    thread_id: threadId,
    author_kind: 'user',
    author_id: 'user',
    role: 'user',
    content: text,
    attachments: [],
    task_id: '',
    reply_to: '',
    reactions: [],
    created_at: new Date().toISOString(),
    edited_at: null,
    deleted_at: null,
  };
}

function appendMessage(threadId: string, message: MessageV2): void {
  const list = snapshot.messages[threadId] || [];
  if (list.some((item) => item.id === message.id)) return;
  let next = list;
  if (message.role === 'user') {
    const localIndex = list.findIndex(
      (item) => item.id.startsWith('local_') && item.content === message.content,
    );
    if (localIndex >= 0) {
      next = [...list];
      next[localIndex] = message;
    }
  }
  if (next === list) next = [...list, message];
  emit({ messages: { ...snapshot.messages, [threadId]: next } });
}

function ensureLive(threadId: string, runId: string): LiveRunV2 {
  const existing = snapshot.live[threadId];
  if (existing) return existing;
  const live: LiveRunV2 = {
    runId,
    threadId,
    status: 'working',
    text: '',
    steps: [],
    error: '',
  };
  emit({ live: { ...snapshot.live, [threadId]: live } });
  return live;
}

function patchLive(threadId: string, patch: Partial<LiveRunV2>): void {
  const current = snapshot.live[threadId];
  if (!current) return;
  emit({ live: { ...snapshot.live, [threadId]: { ...current, ...patch } } });
}

export async function sendMessage(agentId: string, text: string): Promise<void> {
  const body = text.trim();
  if (!body) return;
  const agent = snapshot.agents.find((item) => item.id === agentId);
  let threadId = snapshot.activeThread[agentId] || '';
  if (!threadId) {
    const thread = await newThread(agentId);
    threadId = thread?.id || '';
  }
  if (!threadId) {
    emit({ error: 'Could not create a conversation for this agent.' });
    return;
  }

  const optimistic = localMessage(threadId, body);
  emit({
    messages: { ...snapshot.messages, [threadId]: [...(snapshot.messages[threadId] || []), optimistic] },
    live: {
      ...snapshot.live,
      [threadId]: {
        runId: '',
        threadId,
        status: 'working',
        text: '',
        steps: [],
        error: '',
      },
    },
    error: null,
  });
  if (agent) setAgentStatus(agentId, 'working');

  try {
    const result = await agentsV2Api.sendMessage(threadId, body);
    appendMessage(threadId, result.message);
    patchLive(threadId, { runId: result.run_id });
  } catch (reason) {
    const message = errorText(reason);
    emit({
      error: message,
      messages: {
        ...snapshot.messages,
        [threadId]: (snapshot.messages[threadId] || []).filter((item) => item.id !== optimistic.id),
      },
      live: {
        ...snapshot.live,
        [threadId]: {
          runId: '',
          threadId,
          status: 'failed',
          text: '',
          steps: [],
          error: message,
        },
      },
    });
    if (agent) setAgentStatus(agentId, 'idle');
  }
}

export async function stopRun(agentId: string): Promise<void> {
  const threadId = snapshot.activeThread[agentId] || '';
  const live = snapshot.live[threadId];
  if (!live?.runId) return;
  try {
    await agentsV2Api.stopRun(live.runId);
    patchLive(threadId, { status: 'cancelled' });
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

// ── event stream ─────────────────────────────────────────────────────────

let source: EventSource | null = null;
let refreshTimer: number | undefined;

function scheduleRefresh(): void {
  if (typeof window === 'undefined') return;
  window.clearTimeout(refreshTimer);
  refreshTimer = window.setTimeout(() => {
    void refreshAgents();
  }, 250);
}

function updateStep(threadId: string, data: Record<string, unknown>): void {
  const live = ensureLive(threadId, String(data.run_id || ''));
  const tool = String(data.tool || 'tool');
  const status = String(data.status || 'running') as LiveStepV2['status'];
  const detail = String(data.error || data.output || '');
  const steps = [...live.steps];
  if (status === 'running') {
    steps.push({ id: `${tool}-${steps.length}`, tool, status: 'running', detail: '' });
  } else {
    for (let index = steps.length - 1; index >= 0; index -= 1) {
      if (steps[index].tool === tool && steps[index].status === 'running') {
        steps[index] = { ...steps[index], status, detail };
        break;
      }
    }
  }
  patchLive(threadId, { steps });
}

function handleEvent(event: AgentEventV2): void {
  const data = event.data || {};
  switch (event.type) {
    case 'agent.status': {
      const agentId = String(data.agent_id || '');
      const status = String(data.status || 'idle') as AgentStatusV2;
      if (agentId) setAgentStatus(agentId, status);
      break;
    }
    case 'agent.created':
    case 'agent.updated':
    case 'agent.archived':
      scheduleRefresh();
      break;
    case 'message.created': {
      const message = data as unknown as MessageV2;
      if (message?.id && message.thread_id) appendMessage(message.thread_id, message);
      break;
    }
    case 'message.delta': {
      const threadId = String(data.thread_id || '');
      if (!threadId) break;
      const live = ensureLive(threadId, String(data.run_id || ''));
      const full = typeof data.full === 'string' ? data.full : `${live.text}${String(data.text || '')}`;
      patchLive(threadId, { text: full, status: 'working' });
      break;
    }
    case 'run.started': {
      const threadId = String(data.thread_id || '');
      const agentId = String(data.agent_id || '');
      const runId = String(data.run_id || '');
      if (threadId) {
        const live = ensureLive(threadId, runId);
        if (!live.runId && runId) patchLive(threadId, { runId });
      }
      if (agentId) setAgentStatus(agentId, 'working');
      break;
    }
    case 'run.tool': {
      const threadId = String(data.thread_id || '');
      if (threadId) updateStep(threadId, data);
      break;
    }
    case 'run.completed': {
      const threadId = String(data.thread_id || '');
      const agentId = String(data.agent_id || '');
      const message = data.message as MessageV2 | null | undefined;
      if (threadId && message) appendMessage(threadId, message);
      if (threadId) {
        const live = snapshot.live[threadId];
        if (live) patchLive(threadId, { status: String(data.status || 'completed') as LiveRunV2['status'] });
      }
      if (agentId) setAgentStatus(agentId, 'idle');
      scheduleRefresh();
      break;
    }
    case 'run.failed': {
      const threadId = String(data.thread_id || '');
      const agentId = String(data.agent_id || '');
      if (threadId) patchLive(threadId, { status: 'failed', error: String(data.error || 'Run failed') });
      if (agentId) setAgentStatus(agentId, 'error');
      break;
    }
    default:
      break;
  }
}

export function connectEvents(): void {
  if (typeof window === 'undefined' || typeof EventSource === 'undefined' || source) return;
  const next = new EventSource('/api/v2/events', { withCredentials: true });
  source = next;
  next.onopen = () => emit({ connected: true });
  next.onerror = () => emit({ connected: false });
  next.onmessage = (message) => {
    try {
      const event = JSON.parse(message.data) as AgentEventV2;
      handleEvent(event);
    } catch {
      // A malformed frame must not break the stream.
    }
  };
}

export function disconnectEvents(): void {
  source?.close();
  source = null;
  emit({ connected: false });
}

function onHashChange(): void {
  const route = currentRoute();
  applyRoute(route);
}

if (typeof window !== 'undefined') {
  window.addEventListener('hashchange', onHashChange);
}

export function resetForTests(): void {
  disconnectEvents();
  snapshot = { ...INITIAL, route: currentRoute(), selectedAgentId: currentRoute().agentId };
  listeners.clear();
}
