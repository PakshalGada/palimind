import type {
  AgentSummaryV2,
  AgentV2,
  MessageV2,
  NewAgentPayloadV2,
  ReadinessV2,
  RunV2,
  ThreadV2,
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
    request<Record<string, unknown>>(`/agents/${agentId}/home`),
  listThreads: (agentId: string) =>
    request<{ threads: ThreadV2[] }>(`/agents/${agentId}/threads`),
  createThread: (agentId: string, title = '') =>
    post<{ thread: ThreadV2 }>(`/agents/${agentId}/threads`, { title }),
  listMessages: (threadId: string, limit = 200) =>
    request<{ thread: ThreadV2; messages: MessageV2[] }>(
      `/threads/${threadId}/messages?limit=${limit}`,
    ),
  sendMessage: (threadId: string, text: string) =>
    post<{ run_id: string; thread: ThreadV2; message: MessageV2 }>(
      `/threads/${threadId}/messages`,
      { text },
    ),
  sendToAgent: (agentId: string, text: string) =>
    post<{ run_id: string; thread: ThreadV2; message: MessageV2 }>(
      `/agents/${agentId}/messages`,
      { text },
    ),
  stopRun: (runId: string) => post<{ run: RunV2 }>(`/runs/${runId}/stop`),
  getRun: (runId: string) => request<{ run: RunV2 }>(`/runs/${runId}`),
  providers: () =>
    request<{ providers: { id: string; available: boolean; error?: string }[] }>('/providers'),
  importLegacy: (dryRun = true) =>
    post<Record<string, unknown>>('/agents/import-legacy', { dry_run: dryRun }),
};
