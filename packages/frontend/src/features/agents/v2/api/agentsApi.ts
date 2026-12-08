import type {
  AgentHomeV2,
  AgentSettingsV2,
  AgentSummaryV2,
  AgentV2,
  ControlRoomV2,
  ModelCatalogV2,
  DeskActionV2,
  DeskFrameV2,
  DeskViewV2,
  GoalV2,
  GoalsResponseV2,
  GroupTimelineItemV2,
  GroupV2,
  MessageV2,
  MemoryItemV2,
  ReactionResponseV2,
  NewAgentPayloadV2,
  PolicyMatrixRowV2,
  ProviderAccountV2,
  ReadinessV2,
  ReviewV2,
  RunV2,
  TaskV2,
  TeachSessionV2,
  TransferPreviewV2,
  TransferPullV2,
  TransferPushV2,
  TurnTraceV2,
  ThreadV2,
  TriggerV2,
  UsageSummaryV2,
  WorkResponseV2,
} from '../types';

const BASE = '/api/v2';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    credentials: 'include',
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers || {}),
    },
  });
  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const detail =
      (data as { detail?: string; error?: string } | null)?.detail ||
      (data as { detail?: string; error?: string } | null)?.error ||
      `${response.status} ${response.statusText}`;
    throw new Error(detail);
  }
  return (data ?? {}) as T;
}

function post<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
}

export const agentsV2Api = {
  listAgents: (includeArchived = false) =>
    request<{ agents: AgentSummaryV2[] }>(
      `/agents${includeArchived ? '?include_archived=true' : ''}`,
    ),
  getAgent: (agentId: string) => request<{ agent: AgentSummaryV2 }>(`/agents/${agentId}`),
  models: (provider = '') =>
    request<ModelCatalogV2>(`/models?provider=${encodeURIComponent(provider)}`),
  createAgent: (payload: NewAgentPayloadV2) =>
    post<{ agent: AgentV2; readiness: ReadinessV2 }>('/agents', payload),
  updateAgent: (agentId: string, changes: Partial<NewAgentPayloadV2> | Record<string, unknown>) =>
    request<{ agent: AgentV2; readiness: ReadinessV2 }>(`/agents/${agentId}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  archiveAgent: (agentId: string) => post<{ agent: AgentV2 }>(`/agents/${agentId}/archive`),
  restoreAgent: (agentId: string) => post<{ agent: AgentV2 }>(`/agents/${agentId}/restore`),
  deleteAgent: (agentId: string) =>
    request<{ deleted: boolean }>(`/agents/${agentId}`, { method: 'DELETE' }),
  home: (agentId: string) =>
    request<AgentHomeV2>(`/agents/${agentId}/home`),
  providerAccounts: (provider = '') =>
    request<{ accounts: ProviderAccountV2[] }>(
      `/provider-accounts?provider=${encodeURIComponent(provider)}`,
    ),
  controlRoom: () => request<ControlRoomV2>('/control-room'),
  inbox: () => request<{ reviews: ReviewV2[] }>('/inbox'),
  reviews: (status = '', agentId = '', kind = '') =>
    request<{ reviews: ReviewV2[] }>(
      `/reviews?status=${encodeURIComponent(status)}&agent_id=${encodeURIComponent(agentId)}&kind=${encodeURIComponent(kind)}`,
    ),
  approveReview: (reviewId: string, scope = 'once', preference = '', args?: Record<string, unknown>) =>
    post<{ review: ReviewV2 }>(`/reviews/${reviewId}/approve`, { scope, preference, args }),
  blockReview: (reviewId: string, decision = '') =>
    post<{ review: ReviewV2 }>(`/reviews/${reviewId}/block`, { decision }),
  answerReview: (reviewId: string, answer: string) =>
    post<{ review: ReviewV2 }>(`/reviews/${reviewId}/answer`, { answer }),
  changesReview: (reviewId: string, decision = '') =>
    post<{ review: ReviewV2 }>(`/reviews/${reviewId}/changes`, { decision }),

  // ── work graph ───────────────────────────────────────────────────────
  work: (params: { agentId?: string; goalId?: string; status?: string; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.agentId) search.set('agent_id', params.agentId);
    if (params.goalId) search.set('goal_id', params.goalId);
    if (params.status) search.set('status', params.status);
    if (params.limit) search.set('limit', String(params.limit));
    return request<WorkResponseV2>(`/work?${search.toString()}`);
  },
  listGoals: (agentId = '', status = '') =>
    request<GoalsResponseV2>(
      `/goals?agent_id=${encodeURIComponent(agentId)}&status=${encodeURIComponent(status)}`,
    ),
  createGoal: (
    agentId: string,
    payload: { title: string; intent?: string; success_criteria?: string; cadence?: string },
  ) => post<{ goal: GoalV2 }>(`/agents/${agentId}/goals`, payload),
  updateGoal: (goalId: string, changes: Record<string, unknown>) =>
    request<{ goal: GoalV2 }>(`/goals/${goalId}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  pauseGoal: (goalId: string) => post<{ goal: GoalV2 }>(`/goals/${goalId}/pause`),
  resumeGoal: (goalId: string) => post<{ goal: GoalV2 }>(`/goals/${goalId}/resume`),
  completeGoal: (goalId: string) => post<{ goal: GoalV2 }>(`/goals/${goalId}/complete`),
  deleteGoal: (goalId: string) =>
    request<{ deleted: boolean }>(`/goals/${goalId}`, { method: 'DELETE' }),
  listTasks: (
    agentId: string,
    params: { status?: string; goalId?: string; limit?: number } = {},
  ) => {
    const search = new URLSearchParams();
    if (params.status) search.set('status', params.status);
    if (params.goalId) search.set('goal_id', params.goalId);
    if (params.limit) search.set('limit', String(params.limit));
    return request<WorkResponseV2>(`/agents/${agentId}/tasks?${search.toString()}`);
  },
  createTask: (
    agentId: string,
    payload: {
      title: string;
      brief?: string;
      goal_id?: string;
      origin?: string;
      priority?: number;
      due_at?: string;
      metadata?: Record<string, unknown>;
    },
  ) => post<{ task: TaskV2 }>(`/agents/${agentId}/tasks`, payload),
  getTask: (taskId: string) => request<{ task: TaskV2 }>(`/tasks/${taskId}`),
  updateTask: (taskId: string, changes: Record<string, unknown>) =>
    request<{ task: TaskV2 }>(`/tasks/${taskId}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  runTask: (taskId: string, wait = false) =>
    post<{ task: TaskV2; run_id?: string; run?: RunV2 }>(
      `/tasks/${taskId}/run?wait=${wait ? 'true' : 'false'}`,
    ),
  stopTask: (taskId: string) => post<{ task: TaskV2 }>(`/tasks/${taskId}/stop`),
  closeTask: (taskId: string) => post<{ task: TaskV2 }>(`/tasks/${taskId}/close`),
  reopenTask: (taskId: string) => post<{ task: TaskV2 }>(`/tasks/${taskId}/reopen`),
  reassignTask: (taskId: string, agentId: string) =>
    post<{ task: TaskV2 }>(`/tasks/${taskId}/reassign`, { agent_id: agentId }),

  // ── policy / settings ────────────────────────────────────────────────
  settings: (agentId: string) => request<AgentSettingsV2>(`/agents/${agentId}/settings`),
  policy: (agentId: string) =>
    request<AgentSettingsV2['policy']>(`/agents/${agentId}/policy`),
  updatePolicy: (
    agentId: string,
    payload: {
      autonomy?: string;
      budgets?: Record<string, number>;
      max_concurrent?: number;
      matrix?: PolicyMatrixRowV2[];
    },
  ) =>
    request<AgentSettingsV2['policy']>(`/agents/${agentId}/policy`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  addPolicyRule: (agentId: string, rule: Record<string, unknown>) =>
    post<{ rule: Record<string, unknown> }>(`/agents/${agentId}/policy/rules`, rule),
  audit: (agentId: string, limit = 50) =>
    request<{ audit: Record<string, unknown>[] }>(`/agents/${agentId}/audit?limit=${limit}`),
  usage: (agentId: string) => request<UsageSummaryV2>(`/agents/${agentId}/usage`),

  // ── triggers ─────────────────────────────────────────────────────────
  listTriggers: (agentId: string) =>
    request<{ triggers: TriggerV2[] }>(`/agents/${agentId}/triggers`),
  createTrigger: (agentId: string, payload: Record<string, unknown>) =>
    post<{ trigger: TriggerV2 }>(`/agents/${agentId}/triggers`, payload),
  updateTrigger: (triggerId: string, changes: Record<string, unknown>) =>
    request<{ trigger: TriggerV2 }>(`/triggers/${triggerId}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  deleteTrigger: (triggerId: string) =>
    request<{ deleted: boolean }>(`/triggers/${triggerId}`, { method: 'DELETE' }),
  runTrigger: (triggerId: string) =>
    post<{ task: TaskV2 | null }>(`/triggers/${triggerId}/run`),
  setTriggerEnabled: (triggerId: string, enabled: boolean) =>
    post<{ trigger: TriggerV2 }>(
      `/triggers/${triggerId}/${enabled ? 'enable' : 'disable'}`,
    ),
  triggerHistory: (triggerId: string) =>
    request<{ fires: Record<string, unknown>[] }>(`/triggers/${triggerId}/history`),

  // ── desk ──────────────────────────────────────────────────────────────
  desk: (agentId: string) => request<DeskViewV2>(`/agents/${agentId}/desk`),
  deskFrame: (agentId: string) => request<DeskFrameV2>(`/agents/${agentId}/desk/frame`),
  deskActions: (agentId: string, limit = 100) =>
    request<{ actions: DeskActionV2[] }>(`/agents/${agentId}/desk/actions?limit=${limit}`),
  recordDeskAction: (agentId: string, action: Record<string, unknown>) =>
    post<{ action: DeskActionV2 }>(`/agents/${agentId}/desk/actions`, action),
  deskTakeover: (agentId: string) =>
    post<{ state: DeskViewV2['state'] }>(`/agents/${agentId}/desk/takeover`),
  deskRelease: (agentId: string) =>
    post<{ state: DeskViewV2['state'] }>(`/agents/${agentId}/desk/release`),
  deskStop: (agentId: string) =>
    post<{ state: DeskViewV2['state'] }>(`/agents/${agentId}/desk/stop`),

  // ── teach ─────────────────────────────────────────────────────────────
  teachSessions: (agentId: string) =>
    request<{ sessions: TeachSessionV2[] }>(`/agents/${agentId}/teach`),
  startTeach: (agentId: string, title: string) =>
    post<{ session: TeachSessionV2 }>(`/agents/${agentId}/teach/start`, { title }),
  stopTeach: (sessionId: string) =>
    post<{ session: TeachSessionV2 }>(`/teach/${sessionId}/stop`),
  getTeach: (sessionId: string) => request<{ session: TeachSessionV2 }>(`/teach/${sessionId}`),
  updateTeach: (sessionId: string, changes: Record<string, unknown>) =>
    request<{ session: TeachSessionV2 }>(`/teach/${sessionId}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  dryRunTeach: (sessionId: string) =>
    post<Record<string, unknown>>(`/teach/${sessionId}/dry-run`),
  saveTeach: (sessionId: string) =>
    post<Record<string, unknown>>(`/teach/${sessionId}/save`),
  replayTeach: (sessionId: string, dryRun = false) =>
    post<Record<string, unknown>>(`/teach/${sessionId}/replay`, { dry_run: dryRun }),

  // ── groups ────────────────────────────────────────────────────────────
  groups: (agentId = '') =>
    request<{ groups: GroupV2[] }>(`/groups?agent_id=${encodeURIComponent(agentId)}`),
  group: (groupId: string) => request<{ group: GroupV2 }>(`/groups/${groupId}`),
  createGroup: (payload: Record<string, unknown>) =>
    post<{ group: GroupV2 }>('/groups', payload),
  updateGroup: (groupId: string, changes: Record<string, unknown>) =>
    request<{ group: GroupV2 }>(`/groups/${groupId}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  addGroupMember: (groupId: string, agentId: string, role = 'member') =>
    post<{ group: GroupV2 }>(`/groups/${groupId}/members`, { agent_id: agentId, role }),
  removeGroupMember: (groupId: string, agentId: string) =>
    request<{ group: GroupV2 }>(`/groups/${groupId}/members/${agentId}`, { method: 'DELETE' }),
  groupMessages: (groupId: string) =>
    request<{ messages: Record<string, unknown>[] }>(`/groups/${groupId}/messages`),
  postGroupMessage: (groupId: string, text: string, taskId = '') =>
    post<{ message: Record<string, unknown> }>(`/groups/${groupId}/messages`, {
      text,
      task_id: taskId,
    }),
  groupTimeline: (groupId: string) =>
    request<{ group_id: string; items: GroupTimelineItemV2[] }>(`/groups/${groupId}/timeline`),
  groupTasks: (groupId: string) =>
    request<{ tasks: TaskV2[] }>(`/groups/${groupId}/tasks`),
  createGroupTask: (groupId: string, payload: Record<string, unknown>) =>
    post<{ task: TaskV2 }>(`/groups/${groupId}/tasks`, payload),
  assignGroupTask: (groupId: string, taskId: string, agentId: string) =>
    post<{ task: TaskV2 }>(`/groups/${groupId}/tasks/${taskId}/assign`, { agent_id: agentId }),
  handoffTask: (taskId: string, payload: Record<string, unknown>) =>
    post<{ parent: Record<string, unknown>; child: TaskV2; evidence: Record<string, unknown> }>(
      `/tasks/${taskId}/handoff`,
      payload,
    ),

  // ── memory ────────────────────────────────────────────────────────────
  memory: (agentId: string, status = '') =>
    request<{ memory: MemoryItemV2[]; learning: MemoryItemV2[] }>(
      `/agents/${agentId}/memory?status=${encodeURIComponent(status)}`,
    ),
  createMemory: (agentId: string, payload: Record<string, unknown>) =>
    post<{ memory: MemoryItemV2 }>(`/agents/${agentId}/memory`, payload),
  updateMemory: (memoryId: string, changes: Record<string, unknown>) =>
    request<{ memory: MemoryItemV2 }>(`/memory/${memoryId}`, {
      method: 'PATCH',
      body: JSON.stringify(changes),
    }),
  deleteMemory: (memoryId: string) =>
    request<{ deleted: boolean }>(`/memory/${memoryId}`, { method: 'DELETE' }),
  confirmMemory: (memoryId: string) =>
    post<{ memory: MemoryItemV2 }>(`/memory/${memoryId}/confirm`),
  dismissMemory: (memoryId: string) =>
    post<{ dismissed: boolean }>(`/memory/${memoryId}/dismiss`),
  consolidateMemory: (agentId: string) =>
    post<{ removed: number; remaining: number }>(`/agents/${agentId}/memory/consolidate`),
  listThreads: (agentId: string) =>
    request<{ threads: ThreadV2[] }>(`/agents/${agentId}/threads`),
  createThread: (agentId: string, title = '') =>
    post<{ thread: ThreadV2 }>(`/agents/${agentId}/threads`, { title }),
  listMessages: (threadId: string, limit = 200) =>
    request<{ thread: ThreadV2; messages: MessageV2[] }>(
      `/threads/${threadId}/messages?limit=${limit}`,
    ),
  threadTurns: (threadId: string, limit = 100) =>
    request<{ thread_id: string; turns: TurnTraceV2[] }>(
      `/threads/${threadId}/turns?limit=${limit}`,
    ),
  reactToMessage: (
    threadId: string,
    messageId: string,
    emoji: string,
    actorKind = 'user',
    actorId = 'local-user',
  ) =>
    post<ReactionResponseV2>(
      `/threads/${threadId}/messages/${messageId}/reactions`,
      { emoji, actor_kind: actorKind, actor_id: actorId },
    ),
  unreactToMessage: (
    threadId: string,
    messageId: string,
    emoji: string,
    actorKind = 'user',
    actorId = 'local-user',
  ) =>
    request<ReactionResponseV2>(
      `/threads/${threadId}/messages/${messageId}/reactions?emoji=${encodeURIComponent(
        emoji,
      )}&actor_kind=${encodeURIComponent(actorKind)}&actor_id=${encodeURIComponent(actorId)}`,
      { method: 'DELETE' },
    ),
  sendMessage: (
    threadId: string,
    text: string,
    attachments: Record<string, unknown>[] = [],
  ) =>
    post<{ run_id: string; thread: ThreadV2; message: MessageV2 }>(
      `/threads/${threadId}/messages`,
      { text, attachments },
    ),
  sendToAgent: (
    agentId: string,
    text: string,
    attachments: Record<string, unknown>[] = [],
  ) =>
    post<{ run_id: string; thread: ThreadV2; message: MessageV2 }>(
      `/agents/${agentId}/messages`,
      { text, attachments },
    ),
  stopRun: (runId: string) => post<{ run: RunV2 }>(`/runs/${runId}/stop`),
  getRun: (runId: string) => request<{ run: RunV2 }>(`/runs/${runId}`),
  providers: () =>
    request<{ providers: { id: string; available: boolean; error?: string }[] }>('/providers'),
  importLegacy: (dryRun = true) =>
    post<Record<string, unknown>>('/agents/import-legacy', { dry_run: dryRun }),
  exportAgentArchive: async (agentIds: string[]): Promise<Blob> => {
    const query = agentIds.length ? `?ids=${encodeURIComponent(agentIds.join(','))}` : '';
    const response = await fetch(`${BASE}/agents/export${query}`, { credentials: 'include' });
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    return response.blob();
  },
  previewAgentImport: (data: Blob, conflict: string) =>
    request<TransferPreviewV2>(`/agents/import/preview?conflict=${encodeURIComponent(conflict)}`, {
      method: 'POST',
      body: data,
      headers: { 'Content-Type': 'application/zip' },
    }),
  importAgentArchive: (data: Blob, conflict: string) =>
    request<Record<string, unknown>>(`/agents/import?conflict=${encodeURIComponent(conflict)}`, {
      method: 'POST',
      body: data,
      headers: { 'Content-Type': 'application/zip' },
    }),
  pullAgents: (payload: {
    url: string;
    token: string;
    agent_ids?: string[];
    conflict?: string;
    dry_run?: boolean;
  }) => post<TransferPullV2>('/agents/transfer/pull', payload),
  pushAgents: (payload: {
    url: string;
    token: string;
    agent_ids?: string[];
    conflict?: string;
  }) => post<TransferPushV2>('/agents/transfer/push', payload),
};
