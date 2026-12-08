import { useSyncExternalStore } from 'react';
import { agentsV2Api } from '../api/agentsApi';
import { connectAgentEvents, disconnectAgentEvents } from './events';
import type {
  AgentEventV2,
  AgentHomeV2,
  AgentSettingsV2,
  AgentStatusV2,
  AgentSummaryV2,
  AgentTabV2,
  AgentsRouteV2,
  ControlRoomV2,
  DeskFrameV2,
  DeskViewV2,
  GoalV2,
  GroupTimelineItemV2,
  GroupV2,
  LiveRunV2,
  LiveStepV2,
  MessageV2,
  MemoryItemV2,
  NewAgentPayloadV2,
  PolicyMatrixRowV2,
  ReviewV2,
  TaskV2,
  TeachSessionV2,
  ThreadV2,
  TriggerV2,
  TurnTraceV2,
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
  turns: Record<string, TurnTraceV2[]>;
  live: Record<string, LiveRunV2>;
  loadingThreads: Record<string, boolean>;
  creating: boolean;
  connected: boolean;
  newAgentOpen: boolean;
  newAgentPreset: string;
  newGroupOpen: boolean;
  controlRoom: ControlRoomV2 | null;
  controlLoading: boolean;
  reviews: ReviewV2[];
  homes: Record<string, AgentHomeV2>;
  homeLoading: Record<string, boolean>;
  reviewBusy: Record<string, boolean>;
  workTasks: TaskV2[];
  workGoals: GoalV2[];
  workLoading: boolean;
  workCursor: string;
  selectedTaskId: string | null;
  taskBusy: Record<string, boolean>;
  settings: Record<string, AgentSettingsV2>;
  settingsLoading: Record<string, boolean>;
  savingSettings: boolean;
  triggers: Record<string, TriggerV2[]>;
  triggerLoading: Record<string, boolean>;
  desk: Record<string, DeskViewV2>;
  deskFrames: Record<string, DeskFrameV2>;
  deskLoading: Record<string, boolean>;
  teachSessions: Record<string, TeachSessionV2[]>;
  teachSession: Record<string, TeachSessionV2>;
  teachBusy: Record<string, boolean>;
  groups: GroupV2[];
  group: Record<string, GroupV2>;
  groupTimeline: Record<string, GroupTimelineItemV2[]>;
  groupTasks: Record<string, TaskV2[]>;
  groupLoading: Record<string, boolean>;
  memory: Record<string, { memory: MemoryItemV2[]; learning: MemoryItemV2[] }>;
  memoryBusy: Record<string, boolean>;
}

function currentRoute(): AgentsRouteV2 {
  if (typeof window === 'undefined') return { view: 'index', agentId: null, tab: 'chat' };
  const value = window.location.hash.replace(/^#\/?/, '');
  const parts = value.split('/');
  if (parts[0] === 'agents' && parts[1] === 'groups' && parts[2]) {
    return { view: 'group', agentId: null, groupId: parts[2], tab: 'chat' };
  }
  if (parts[0] === 'agents' && parts[1] === 'agent' && parts[2]) {
    // Old deep links may carry /chat, /work, /desk, /files or /settings.
    // Every agent now has exactly one surface: its conversation.
    return { view: 'agent', agentId: parts[2], tab: 'chat' };
  }
  return { view: 'index', agentId: null, tab: 'chat' };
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
  turns: {},
  live: {},
  loadingThreads: {},
  creating: false,
  connected: false,
  newAgentOpen: false,
  newAgentPreset: '',
  newGroupOpen: false,
  controlRoom: null,
  controlLoading: false,
  reviews: [],
  homes: {},
  homeLoading: {},
  reviewBusy: {},
  workTasks: [],
  workGoals: [],
  workLoading: false,
  workCursor: '',
  selectedTaskId: null,
  taskBusy: {},
  settings: {},
  settingsLoading: {},
  savingSettings: false,
  triggers: {},
  triggerLoading: {},
  desk: {},
  deskFrames: {},
  deskLoading: {},
  teachSessions: {},
  teachSession: {},
  teachBusy: {},
  groups: [],
  group: {},
  groupTimeline: {},
  groupTasks: {},
  groupLoading: {},
  memory: {},
  memoryBusy: {},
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

const LAST_AGENT_KEY = 'palimind:agents:last';

export function rememberAgent(agentId: string): void {
  if (typeof window === 'undefined' || !agentId) return;
  try {
    window.localStorage.setItem(LAST_AGENT_KEY, agentId);
  } catch {
    // Storage is optional (private mode, quota); auto-open falls back to first.
  }
}

export function lastAgentId(): string {
  if (typeof window === 'undefined') return '';
  try {
    return window.localStorage.getItem(LAST_AGENT_KEY) || '';
  } catch {
    return '';
  }
}

export async function refreshReviews(): Promise<void> {
  try {
    const data = await agentsV2Api.inbox();
    emit({ reviews: data.reviews || [] });
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function refreshControlRoom(): Promise<void> {
  emit({ controlLoading: true });
  try {
    const data = await agentsV2Api.controlRoom();
    emit({
      controlRoom: data,
      reviews: data.needs_you || [],
      controlLoading: false,
      agents: data.agents || snapshot.agents,
      loaded: true,
    });
  } catch (reason) {
    emit({ controlLoading: false, error: errorText(reason) });
  }
}

export async function refreshAgentHome(agentId: string): Promise<void> {
  if (snapshot.homeLoading[agentId]) return;
  emit({ homeLoading: { ...snapshot.homeLoading, [agentId]: true } });
  try {
    const home = await agentsV2Api.home(agentId);
    emit({
      homes: { ...snapshot.homes, [agentId]: home },
      homeLoading: { ...snapshot.homeLoading, [agentId]: false },
    });
  } catch (reason) {
    emit({
      homeLoading: { ...snapshot.homeLoading, [agentId]: false },
      error: errorText(reason),
    });
  }
}

export async function refreshSettings(agentId: string): Promise<void> {
  if (snapshot.settingsLoading[agentId]) return;
  emit({ settingsLoading: { ...snapshot.settingsLoading, [agentId]: true } });
  try {
    const settings = await agentsV2Api.settings(agentId);
    emit({
      settings: { ...snapshot.settings, [agentId]: settings },
      settingsLoading: { ...snapshot.settingsLoading, [agentId]: false },
    });
  } catch (reason) {
    emit({
      settingsLoading: { ...snapshot.settingsLoading, [agentId]: false },
      error: errorText(reason),
    });
  }
}

export async function saveAgentSettings(
  agentId: string,
  changes: Record<string, unknown>,
  policy?: {
    autonomy?: string;
    budgets?: Record<string, number>;
    max_concurrent?: number;
    matrix?: PolicyMatrixRowV2[];
  },
): Promise<boolean> {
  emit({ savingSettings: true, error: null });
  try {
    await agentsV2Api.updateAgent(agentId, changes);
    if (policy) await agentsV2Api.updatePolicy(agentId, policy);
    await refreshAgents();
    await refreshSettings(agentId);
    await refreshAgentHome(agentId);
    emit({ savingSettings: false });
    return true;
  } catch (reason) {
    emit({ savingSettings: false, error: errorText(reason) });
    return false;
  }
}

// ── triggers ─────────────────────────────────────────────────────────────

export async function refreshTriggers(agentId: string): Promise<void> {
  if (snapshot.triggerLoading[agentId]) return;
  emit({ triggerLoading: { ...snapshot.triggerLoading, [agentId]: true } });
  try {
    const data = await agentsV2Api.listTriggers(agentId);
    emit({
      triggers: { ...snapshot.triggers, [agentId]: data.triggers || [] },
      triggerLoading: { ...snapshot.triggerLoading, [agentId]: false },
    });
  } catch (reason) {
    emit({
      triggerLoading: { ...snapshot.triggerLoading, [agentId]: false },
      error: errorText(reason),
    });
  }
}

export async function createTrigger(
  agentId: string,
  payload: Record<string, unknown>,
): Promise<TriggerV2 | null> {
  try {
    const data = await agentsV2Api.createTrigger(agentId, payload);
    emit({
      triggers: {
        ...snapshot.triggers,
        [agentId]: [data.trigger, ...(snapshot.triggers[agentId] || [])],
      },
    });
    await refreshControlRoom();
    await refreshAgentHome(agentId);
    return data.trigger;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function updateTrigger(
  agentId: string,
  triggerId: string,
  changes: Record<string, unknown>,
): Promise<void> {
  try {
    const data = await agentsV2Api.updateTrigger(triggerId, changes);
    emit({
      triggers: {
        ...snapshot.triggers,
        [agentId]: (snapshot.triggers[agentId] || []).map((item) =>
          item.id === triggerId ? data.trigger : item,
        ),
      },
    });
    await refreshControlRoom();
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function setTriggerEnabled(
  agentId: string,
  triggerId: string,
  enabled: boolean,
): Promise<void> {
  try {
    const data = await agentsV2Api.setTriggerEnabled(triggerId, enabled);
    emit({
      triggers: {
        ...snapshot.triggers,
        [agentId]: (snapshot.triggers[agentId] || []).map((item) =>
          item.id === triggerId ? data.trigger : item,
        ),
      },
    });
    await refreshControlRoom();
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function runTrigger(agentId: string, triggerId: string): Promise<void> {
  try {
    await agentsV2Api.runTrigger(triggerId);
    await refreshWork(agentId);
    await refreshControlRoom();
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function getTriggerHistory(
  triggerId: string,
): Promise<Record<string, unknown>[]> {
  try {
    const data = await agentsV2Api.triggerHistory(triggerId);
    return data.fires || [];
  } catch (reason) {
    emit({ error: errorText(reason) });
    return [];
  }
}

export async function deleteTrigger(agentId: string, triggerId: string): Promise<void> {
  try {
    await agentsV2Api.deleteTrigger(triggerId);
    emit({
      triggers: {
        ...snapshot.triggers,
        [agentId]: (snapshot.triggers[agentId] || []).filter((item) => item.id !== triggerId),
      },
    });
    await refreshControlRoom();
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

// ── desk ─────────────────────────────────────────────────────────────────

export async function refreshDesk(agentId: string): Promise<void> {
  if (snapshot.deskLoading[agentId]) return;
  emit({ deskLoading: { ...snapshot.deskLoading, [agentId]: true } });
  try {
    const desk = await agentsV2Api.desk(agentId);
    emit({
      desk: { ...snapshot.desk, [agentId]: desk },
      deskLoading: { ...snapshot.deskLoading, [agentId]: false },
    });
  } catch (reason) {
    emit({
      deskLoading: { ...snapshot.deskLoading, [agentId]: false },
      error: errorText(reason),
    });
  }
}

export async function captureDeskFrame(agentId: string): Promise<void> {
  try {
    const frame = await agentsV2Api.deskFrame(agentId);
    emit({ deskFrames: { ...snapshot.deskFrames, [agentId]: frame } });
  } catch (reason) {
    emit({
      deskFrames: {
        ...snapshot.deskFrames,
        [agentId]: { available: false, error: errorText(reason) },
      },
    });
  }
}

export async function deskTakeover(agentId: string): Promise<void> {
  try {
    await agentsV2Api.deskTakeover(agentId);
    await refreshDesk(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function deskRelease(agentId: string): Promise<void> {
  try {
    await agentsV2Api.deskRelease(agentId);
    await refreshDesk(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function deskStop(agentId: string): Promise<void> {
  try {
    await agentsV2Api.deskStop(agentId);
    emit({ deskFrames: { ...snapshot.deskFrames, [agentId]: { available: false } } });
    await refreshDesk(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

// ── teach ────────────────────────────────────────────────────────────────

export async function refreshTeach(agentId: string): Promise<void> {
  try {
    const data = await agentsV2Api.teachSessions(agentId);
    emit({ teachSessions: { ...snapshot.teachSessions, [agentId]: data.sessions || [] } });
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

function putTeachSession(session: TeachSessionV2): void {
  emit({
    teachSession: { ...snapshot.teachSession, [session.id]: session },
    teachSessions: {
      ...snapshot.teachSessions,
      [session.agent_id]: [
        session,
        ...(snapshot.teachSessions[session.agent_id] || []).filter(
          (item) => item.id !== session.id,
        ),
      ],
    },
  });
}

export async function startTeach(agentId: string, title = ''): Promise<TeachSessionV2 | null> {
  try {
    const data = await agentsV2Api.startTeach(agentId, title);
    putTeachSession(data.session);
    return data.session;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function stopTeach(sessionId: string): Promise<TeachSessionV2 | null> {
  if (snapshot.teachBusy[sessionId]) return null;
  emit({ teachBusy: { ...snapshot.teachBusy, [sessionId]: true } });
  try {
    const data = await agentsV2Api.stopTeach(sessionId);
    putTeachSession(data.session);
    return data.session;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  } finally {
    emit({ teachBusy: { ...snapshot.teachBusy, [sessionId]: false } });
  }
}

export async function refreshTeachSession(sessionId: string): Promise<void> {
  try {
    const data = await agentsV2Api.getTeach(sessionId);
    putTeachSession(data.session);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function updateTeachDraft(
  sessionId: string,
  draft: Record<string, unknown>,
): Promise<void> {
  try {
    const data = await agentsV2Api.updateTeach(sessionId, { draft });
    putTeachSession(data.session);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function dryRunTeach(sessionId: string): Promise<Record<string, unknown> | null> {
  try {
    return await agentsV2Api.dryRunTeach(sessionId);
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function saveTeach(sessionId: string): Promise<Record<string, unknown> | null> {
  try {
    const result = await agentsV2Api.saveTeach(sessionId);
    await refreshTeachSession(sessionId);
    return result;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function replayTeach(
  sessionId: string,
  dryRun = false,
): Promise<Record<string, unknown> | null> {
  try {
    return await agentsV2Api.replayTeach(sessionId, dryRun);
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

// ── groups ───────────────────────────────────────────────────────────────

export async function refreshGroups(agentId = ''): Promise<void> {
  try {
    const data = await agentsV2Api.groups(agentId);
    emit({ groups: data.groups || [] });
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function loadGroup(groupId: string): Promise<void> {
  if (snapshot.groupLoading[groupId]) return;
  emit({ groupLoading: { ...snapshot.groupLoading, [groupId]: true } });
  try {
    const [group, timeline, tasks] = await Promise.all([
      agentsV2Api.group(groupId),
      agentsV2Api.groupTimeline(groupId),
      agentsV2Api.groupTasks(groupId),
    ]);
    emit({
      group: { ...snapshot.group, [groupId]: group.group },
      groupTimeline: { ...snapshot.groupTimeline, [groupId]: timeline.items || [] },
      groupTasks: { ...snapshot.groupTasks, [groupId]: tasks.tasks || [] },
      groupLoading: { ...snapshot.groupLoading, [groupId]: false },
    });
  } catch (reason) {
    emit({
      groupLoading: { ...snapshot.groupLoading, [groupId]: false },
      error: errorText(reason),
    });
  }
}

export async function createGroup(payload: Record<string, unknown>): Promise<GroupV2 | null> {
  try {
    const data = await agentsV2Api.createGroup(payload);
    emit({
      groups: [data.group, ...snapshot.groups.filter((item) => item.id !== data.group.id)],
      group: { ...snapshot.group, [data.group.id]: data.group },
    });
    return data.group;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function addGroupMember(
  groupId: string,
  agentId: string,
  role = 'member',
): Promise<void> {
  try {
    const data = await agentsV2Api.addGroupMember(groupId, agentId, role);
    emit({ group: { ...snapshot.group, [groupId]: data.group } });
    await loadGroup(groupId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function removeGroupMember(groupId: string, agentId: string): Promise<void> {
  try {
    const data = await agentsV2Api.removeGroupMember(groupId, agentId);
    emit({ group: { ...snapshot.group, [groupId]: data.group } });
    await loadGroup(groupId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function postGroupMessage(groupId: string, text: string): Promise<void> {
  try {
    await agentsV2Api.postGroupMessage(groupId, text);
    await loadGroup(groupId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function createGroupTask(
  groupId: string,
  payload: Record<string, unknown>,
): Promise<TaskV2 | null> {
  try {
    const data = await agentsV2Api.createGroupTask(groupId, payload);
    await loadGroup(groupId);
    await refreshWork();
    return data.task;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function assignGroupTask(
  groupId: string,
  taskId: string,
  agentId: string,
): Promise<void> {
  try {
    await agentsV2Api.assignGroupTask(groupId, taskId, agentId);
    await loadGroup(groupId);
    await refreshWork();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function handoffTask(
  task: TaskV2,
  payload: { agentId: string; groupId?: string; brief?: string; title?: string },
): Promise<TaskV2 | null> {
  try {
    const data = await agentsV2Api.handoffTask(task.id, {
      agent_id: payload.agentId,
      group_id: payload.groupId || task.group_id || '',
      brief: payload.brief || '',
      title: payload.title || '',
    });
    await refreshWork(task.agent_id);
    await refreshWork(payload.agentId);
    if (payload.groupId || task.group_id) {
      await loadGroup(payload.groupId || task.group_id);
    }
    await refreshControlRoom();
    return data.child;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

// ── memory ───────────────────────────────────────────────────────────────

export async function refreshMemory(agentId: string): Promise<void> {
  try {
    const data = await agentsV2Api.memory(agentId);
    emit({
      memory: {
        ...snapshot.memory,
        [agentId]: { memory: data.memory || [], learning: data.learning || [] },
      },
    });
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function addMemory(agentId: string, payload: Record<string, unknown>): Promise<void> {
  try {
    await agentsV2Api.createMemory(agentId, payload);
    await refreshMemory(agentId);
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function updateMemory(
  agentId: string,
  memoryId: string,
  changes: Record<string, unknown>,
): Promise<void> {
  try {
    await agentsV2Api.updateMemory(memoryId, changes);
    await refreshMemory(agentId);
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function deleteMemory(agentId: string, memoryId: string): Promise<void> {
  try {
    await agentsV2Api.deleteMemory(memoryId);
    await refreshMemory(agentId);
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function confirmMemory(agentId: string, memoryId: string): Promise<void> {
  try {
    await agentsV2Api.confirmMemory(memoryId);
    await refreshMemory(agentId);
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function dismissMemory(agentId: string, memoryId: string): Promise<void> {
  try {
    await agentsV2Api.dismissMemory(memoryId);
    await refreshMemory(agentId);
    await refreshAgentHome(agentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function decideReview(
  reviewId: string,
  action: 'approve' | 'block' | 'answer' | 'changes',
  options: {
    scope?: string;
    answer?: string;
    decision?: string;
    preference?: string;
    args?: Record<string, unknown>;
  } = {},
): Promise<void> {
  if (snapshot.reviewBusy[reviewId]) return;
  emit({ reviewBusy: { ...snapshot.reviewBusy, [reviewId]: true } });
  try {
    if (action === 'approve') {
      await agentsV2Api.approveReview(
        reviewId,
        options.scope || 'once',
        options.preference || '',
        options.args,
      );
    } else if (action === 'block') {
      await agentsV2Api.blockReview(reviewId, options.decision || '');
    } else if (action === 'changes') {
      await agentsV2Api.changesReview(reviewId, options.decision || '');
    } else {
      await agentsV2Api.answerReview(reviewId, options.answer || '');
    }
    const review = snapshot.reviews.find((item) => item.id === reviewId);
    await refreshReviews();
    if (review?.thread_id) {
      window.setTimeout(() => {
        void loadMessages(review.thread_id);
        void refreshAgents();
      }, 700);
    }
  } catch (reason) {
    emit({ error: errorText(reason) });
  } finally {
    emit({ reviewBusy: { ...snapshot.reviewBusy, [reviewId]: false } });
  }
}

// ── work graph ───────────────────────────────────────────────────────────

export async function refreshGoals(agentId = ''): Promise<void> {
  try {
    const data = await agentsV2Api.listGoals(agentId);
    emit({ workGoals: data.goals || [] });
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function refreshWork(agentId = '', status = ''): Promise<void> {
  emit({ workLoading: true });
  try {
    const [tasks, goals] = await Promise.all([
      agentsV2Api.work({ agentId, status, limit: 200 }),
      agentsV2Api.listGoals(agentId),
    ]);
    emit({
      workTasks: tasks.tasks || [],
      workCursor: tasks.next_cursor || '',
      workGoals: goals.goals || [],
      workLoading: false,
    });
  } catch (reason) {
    emit({ workLoading: false, error: errorText(reason) });
  }
}

export async function refreshTask(taskId: string): Promise<TaskV2 | null> {
  try {
    const data = await agentsV2Api.getTask(taskId);
    const task = data.task;
    emit({
      workTasks: snapshot.workTasks.map((item) => (item.id === task.id ? task : item)),
      selectedTaskId: task.id,
    });
    return task;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export function selectTask(taskId: string | null): void {
  emit({ selectedTaskId: taskId });
}

export async function createTask(
  agentId: string,
  payload: {
    title: string;
    brief?: string;
    goalId?: string;
    origin?: string;
    priority?: number;
    metadata?: Record<string, unknown>;
  },
  run = false,
): Promise<TaskV2 | null> {
  try {
    const data = await agentsV2Api.createTask(agentId, {
      title: payload.title,
      brief: payload.brief || "",
      goal_id: payload.goalId || "",
      origin: payload.origin || 'user',
      priority: payload.priority || 0,
      metadata: payload.metadata || {},
    });
    const task = data.task;
    emit({
      workTasks: [task, ...snapshot.workTasks.filter((item) => item.id !== task.id)],
      selectedTaskId: task.id,
    });
    await refreshControlRoom();
    if (run) await runTask(task.id);
    return task;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function createGoal(
  agentId: string,
  payload: { title: string; intent?: string; success_criteria?: string; cadence?: string },
): Promise<GoalV2 | null> {
  try {
    const data = await agentsV2Api.createGoal(agentId, payload);
    emit({ workGoals: [data.goal, ...snapshot.workGoals] });
    await refreshControlRoom();
    if (snapshot.selectedAgentId) void refreshAgentHome(snapshot.selectedAgentId);
    return data.goal;
  } catch (reason) {
    emit({ error: errorText(reason) });
    return null;
  }
}

export async function runTask(taskId: string): Promise<void> {
  if (snapshot.taskBusy[taskId]) return;
  emit({ taskBusy: { ...snapshot.taskBusy, [taskId]: true } });
  try {
    await agentsV2Api.runTask(taskId);
    await refreshTask(taskId);
    await refreshControlRoom();
    if (snapshot.selectedAgentId) void refreshAgentHome(snapshot.selectedAgentId);
  } catch (reason) {
    emit({ error: errorText(reason) });
  } finally {
    emit({ taskBusy: { ...snapshot.taskBusy, [taskId]: false } });
  }
}

export async function stopTask(taskId: string): Promise<void> {
  try {
    await agentsV2Api.stopTask(taskId);
    await refreshTask(taskId);
    await refreshControlRoom();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function closeTask(taskId: string): Promise<void> {
  try {
    await agentsV2Api.closeTask(taskId);
    await refreshTask(taskId);
    await refreshWork();
    await refreshControlRoom();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function reopenTask(taskId: string): Promise<void> {
  try {
    await agentsV2Api.reopenTask(taskId);
    await refreshTask(taskId);
    await refreshWork();
    await refreshControlRoom();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function moveTask(taskId: string, status: string): Promise<void> {
  try {
    await agentsV2Api.updateTask(taskId, { status });
    await refreshTask(taskId);
    await refreshWork();
    await refreshControlRoom();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function reassignTask(taskId: string, agentId: string): Promise<void> {
  try {
    await agentsV2Api.reassignTask(taskId, agentId);
    await refreshTask(taskId);
    await refreshWork();
    await refreshControlRoom();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function setGoalState(
  goalId: string,
  action: 'pause' | 'resume' | 'complete' | 'delete',
): Promise<void> {
  try {
    if (action === 'pause') await agentsV2Api.pauseGoal(goalId);
    else if (action === 'resume') await agentsV2Api.resumeGoal(goalId);
    else if (action === 'complete') await agentsV2Api.completeGoal(goalId);
    else await agentsV2Api.deleteGoal(goalId);
    await refreshWork();
    await refreshControlRoom();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

export async function loadThreads(agentId: string): Promise<void> {
  try {
    const data = await agentsV2Api.listThreads(agentId);
    const threads = data.threads || [];
    const current = snapshot.activeThread[agentId];
    const chatThreads = threads.filter((thread) => thread.kind === 'chat');
    const active = threads.some((thread) => thread.id === current)
      ? current
      : chatThreads[0]?.id ?? threads[0]?.id ?? '';
    emit({
      threads: { ...snapshot.threads, [agentId]: threads },
      activeThread: { ...snapshot.activeThread, [agentId]: active },
    });
    if (active) await loadMessages(active);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

const conversationTasks = new Map<string, Promise<void>>();

async function openConversation(agentId: string): Promise<void> {
  await ensureAgentsLoaded();
  const agent = snapshot.agents.find((item) => item.id === agentId);
  const current = snapshot.activeThread[agentId] || '';
  const known = snapshot.threads[agentId]?.find((thread) => thread.id === current);
  const currentIsChat = !known || known.kind === 'chat';
  // Older backends predate `chat_thread_id`; fall back to their thread_id
  // rather than creating a duplicate conversation during a rolling restart.
  const hasChatThreadField = agent ? 'chat_thread_id' in agent : false;
  const threadId =
    (currentIsChat && current) ||
    agent?.chat_thread_id ||
    (!hasChatThreadField ? agent?.thread_id : '') ||
    '';
  if (threadId) {
    if (current !== threadId) {
      emit({ activeThread: { ...snapshot.activeThread, [agentId]: threadId } });
    }
    if (!snapshot.messages[threadId]) await loadMessages(threadId);
    return;
  }
  // First message for this agent: create its chat thread exactly once. The
  // composer and the empty state both wait for this, so there is no visible
  // "new conversation" control.
  const thread = await newThread(agentId);
  if (thread) {
    emit({
      agents: snapshot.agents.map((item) =>
        item.id === agentId ? { ...item, chat_thread_id: thread.id, thread_id: thread.id } : item,
      ),
    });
  }
}

/**
 * Open the agent's one persistent conversation.
 *
 * Every agent owns a single chat thread. Work, routines and task runs write to
 * their own threads and never replace this conversation. Concurrent callers
 * (roster click + view mount) share one task so a new agent never gets two
 * chat threads.
 */
export function ensureConversation(agentId: string): Promise<void> {
  const running = conversationTasks.get(agentId);
  if (running) return running;
  const task = openConversation(agentId).finally(() => {
    conversationTasks.delete(agentId);
  });
  conversationTasks.set(agentId, task);
  return task;
}

export async function loadMessages(threadId: string): Promise<void> {
  if (snapshot.loadingThreads[threadId]) return;
  emit({ loadingThreads: { ...snapshot.loadingThreads, [threadId]: true } });
  try {
    const [data, turnData] = await Promise.all([
      agentsV2Api.listMessages(threadId),
      agentsV2Api.threadTurns(threadId).catch(() => ({ thread_id: threadId, turns: [] })),
    ]);
    emit({
      messages: { ...snapshot.messages, [threadId]: data.messages || [] },
      turns: { ...snapshot.turns, [threadId]: turnData.turns || [] },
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
    let hash = '#agents';
    if (route.view === 'group' && route.groupId) {
      hash = `#agents/groups/${route.groupId}`;
    } else if (route.view === 'agent' && route.agentId) {
      hash = `#agents/agent/${route.agentId}`;
    }
    if (window.location.hash !== hash) window.location.hash = hash;
  }
}

export async function selectAgent(agentId: string): Promise<void> {
  navigate({ view: 'agent', agentId, tab: 'chat' });
  rememberAgent(agentId);
  await ensureConversation(agentId);
}

/** Kept for callers that still describe a tab; there is only chat now. */
export function setAgentTab(agentId: string, _tab: AgentTabV2): void {
  void selectAgent(agentId);
}

export function openWork(agentId = ''): void {
  if (agentId) void selectAgent(agentId);
}

export async function openGroup(groupId: string): Promise<void> {
  navigate({ view: 'group', agentId: null, groupId, tab: 'chat' });
  await loadGroup(groupId);
}

export function openIndex(): void {
  navigate({ view: 'index', agentId: null, tab: 'chat' });
}

export function openNewAgent(preset = ''): void {
  emit({ newAgentOpen: true, newAgentPreset: preset });
}

export function closeNewAgent(): void {
  emit({ newAgentOpen: false, newAgentPreset: '' });
}

export function openNewGroup(): void {
  emit({ newGroupOpen: true });
}

export function closeNewGroup(): void {
  emit({ newGroupOpen: false });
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

export async function setAgentModel(
  agentId: string,
  model: string,
  provider: string,
): Promise<void> {
  try {
    await agentsV2Api.updateAgent(agentId, { model: { provider, model } });
    await refreshAgents();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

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

function localMessage(
  threadId: string,
  text: string,
  attachments: Record<string, unknown>[] = [],
): MessageV2 {
  return {
    id: `local_${Date.now().toString(36)}`,
    thread_id: threadId,
    author_kind: 'user',
    author_id: 'user',
    role: 'user',
    content: text,
    attachments,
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

function replaceMessage(threadId: string, message: MessageV2): void {
  const list = snapshot.messages[threadId] || [];
  const index = list.findIndex((item) => item.id === message.id);
  if (index < 0) return;
  const next = [...list];
  next[index] = message;
  emit({ messages: { ...snapshot.messages, [threadId]: next } });
}

export async function toggleReaction(
  threadId: string,
  messageId: string,
  emoji: string,
): Promise<void> {
  const found = (snapshot.messages[threadId] || []).find((item) => item.id === messageId);
  const reacted = (found?.reactions || []).some(
    (item) =>
      item.emoji === emoji && item.actor_kind === 'user' && item.actor_id === 'local-user',
  );
  try {
    const data = reacted
      ? await agentsV2Api.unreactToMessage(threadId, messageId, emoji)
      : await agentsV2Api.reactToMessage(threadId, messageId, emoji);
    replaceMessage(threadId, data.message);
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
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

export async function sendMessage(
  agentId: string,
  text: string,
  attachments: Record<string, unknown>[] = [],
): Promise<void> {
  const body = text.trim();
  if (!body) return;
  const agent = snapshot.agents.find((item) => item.id === agentId);
  let threadId = snapshot.activeThread[agentId] || '';
  if (!threadId) {
    await ensureConversation(agentId);
    threadId = snapshot.activeThread[agentId] || '';
  }
  if (!threadId) {
    emit({ error: 'Could not open a conversation for this agent.' });
    return;
  }

  const optimistic = localMessage(threadId, body, attachments);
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
  if (agent) {
    setAgentStatus(agentId, 'working');
    updateAgent(agentId, {
      last_message: { role: 'user', text: body.slice(0, 180), at: new Date().toISOString() },
    });
  }

  try {
    const result = await agentsV2Api.sendMessage(threadId, body, attachments);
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

export async function stopRunById(runId: string): Promise<void> {
  try {
    await agentsV2Api.stopRun(runId);
    await refreshControlRoom();
  } catch (reason) {
    emit({ error: errorText(reason) });
  }
}

// ── event stream ─────────────────────────────────────────────────────────

let refreshTimer: number | undefined;
let dashboardTimer: number | undefined;
let workTimer: number | undefined;
let triggerTimer: number | undefined;
let deskTimer: number | undefined;

function scheduleRefresh(): void {
  if (typeof window === 'undefined') return;
  window.clearTimeout(refreshTimer);
  refreshTimer = window.setTimeout(() => {
    void refreshAgents();
  }, 250);
}

function scheduleWork(agentId = ''): void {
  if (typeof window === 'undefined') return;
  window.clearTimeout(workTimer);
  workTimer = window.setTimeout(() => {
    void refreshWork(agentId);
  }, 250);
}

function scheduleTriggers(agentId = ''): void {
  if (typeof window === 'undefined' || !agentId) return;
  window.clearTimeout(triggerTimer);
  triggerTimer = window.setTimeout(() => {
    void refreshTriggers(agentId);
  }, 250);
}

function scheduleDesk(agentId = ''): void {
  if (typeof window === 'undefined' || !agentId) return;
  window.clearTimeout(deskTimer);
  deskTimer = window.setTimeout(() => {
    void refreshDesk(agentId);
    const recording = Object.values(snapshot.teachSession).find(
      (session) => session.agent_id === agentId && session.status === 'recording',
    );
    if (recording) void refreshTeachSession(recording.id);
  }, 250);
}

function scheduleDashboard(_agentId = ''): void {
  if (typeof window === 'undefined') return;
  window.clearTimeout(dashboardTimer);
  dashboardTimer = window.setTimeout(() => {
    void refreshReviews();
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
      scheduleDashboard(agentId);
      break;
    }
    case 'agent.created':
    case 'agent.updated':
    case 'agent.archived':
      scheduleRefresh();
      scheduleDashboard();
      break;
    case 'message.created': {
      const message = data as unknown as MessageV2;
      if (message?.id && message.thread_id) appendMessage(message.thread_id, message);
      break;
    }
    case 'message.reacted': {
      const message = (data.message || data) as unknown as MessageV2;
      if (message?.id && message.thread_id) replaceMessage(message.thread_id, message);
      break;
    }
    case 'message.delta': {
      const threadId = String(data.thread_id || '');
      if (!threadId) break;
      const live = ensureLive(threadId, String(data.run_id || ''));
      const full = typeof data.full === 'string' ? data.full : `${live.text}${String(data.text || '')}`;
      patchLive(threadId, { text: full, status: live.status === 'waiting' ? 'waiting' : 'working' });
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
      scheduleDashboard(agentId);
      break;
    }
    case 'run.step': {
      const threadId = String(data.thread_id || '');
      if (!threadId) break;
      const live = ensureLive(threadId, String(data.run_id || ''));
      const phase = String(data.phase || '');
      const status = phase === 'waiting' ? 'waiting' : live.status === 'waiting' ? 'working' : live.status;
      patchLive(threadId, { status });
      scheduleDashboard(String(data.agent_id || ''));
      break;
    }
    case 'run.tool': {
      const threadId = String(data.thread_id || '');
      if (threadId) updateStep(threadId, data);
      scheduleDashboard(String(data.agent_id || ''));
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
      scheduleDashboard(agentId);
      break;
    }
    case 'run.failed': {
      const threadId = String(data.thread_id || '');
      const agentId = String(data.agent_id || '');
      if (threadId) patchLive(threadId, { status: 'failed', error: String(data.error || 'Run failed') });
      if (agentId) setAgentStatus(agentId, 'error');
      scheduleDashboard(agentId);
      break;
    }
    case 'review.created':
    case 'review.resolved':
    case 'approval.requested':
    case 'approval.resolved':
    case 'question.asked':
    case 'question.answered':
      scheduleDashboard(String(data.agent_id || ''));
      scheduleWork(String(data.agent_id || ''));
      break;
    case 'goal.created':
    case 'goal.updated':
    case 'goal.completed':
    case 'task.created':
    case 'task.updated':
    case 'task.assigned':
    case 'work.changed':
      scheduleWork(String(data.agent_id || ''));
      scheduleDashboard(String(data.agent_id || ''));
      scheduleRefresh();
      if (data.scope === 'group' || data.scope === 'memory') {
        void refreshGroups();
        if (snapshot.route.view === 'group' && snapshot.route.groupId) {
          void loadGroup(snapshot.route.groupId);
        }
      }
      break;
    case 'group.message':
    case 'group.task': {
      const groupId = String(data.group_id || '');
      void refreshGroups();
      if (groupId) void loadGroup(groupId);
      break;
    }
    case 'trigger.created':
    case 'trigger.fired':
    case 'trigger.failed':
    case 'trigger.skipped': {
      const agentId = String(data.agent_id || (data.agent as { id?: string } | undefined)?.id || '');
      scheduleTriggers(agentId);
      scheduleWork(agentId);
      scheduleDashboard(agentId);
      break;
    }
    case 'desk.action':
    case 'desk.frame':
    case 'desk.takeover':
      scheduleDesk(String(data.agent_id || ''));
      break;
    default:
      break;
  }
}

export function connectEvents(): void {
  connectAgentEvents(handleEvent, (connected) => {
    emit({ connected });
    if (connected) {
      // Reconnect catch-up. The EventSource replays missed events; refresh the
      // roster and inbox once so a long disconnect cannot leave stale state.
      void refreshAgents();
      void refreshReviews();
    }
  });
}

export function disconnectEvents(): void {
  disconnectAgentEvents();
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
