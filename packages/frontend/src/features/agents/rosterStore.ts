import { useSyncExternalStore } from 'react';
import { api } from '../../api';
import type { AgentListItem, BrowserTakeover, Channel, Team } from '../../types';

export interface AgentRosterSnapshot {
  /** Every agent, including disabled and hidden ones. */
  agents: AgentListItem[];
  teams: Team[];
  channels: Channel[];
  takeovers: BrowserTakeover[];
  loading: boolean;
  error: string | null;
  loadedAt: number | null;
}

const INITIAL: AgentRosterSnapshot = {
  agents: [],
  teams: [],
  channels: [],
  takeovers: [],
  loading: true,
  error: null,
  loadedAt: null,
};

let snapshot: AgentRosterSnapshot = INITIAL;
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit(next: Partial<AgentRosterSnapshot>): void {
  snapshot = { ...snapshot, ...next };
  for (const listener of listeners) listener();
}

function errorText(reason: unknown, fallback: string): string {
  return reason instanceof Error ? reason.message : fallback;
}

/**
 * One shared agent roster for the sidebar, HQ, chat and settings surfaces.
 *
 * The old hook fetched from every surface on its own interval, which produced
 * duplicate requests and let names/avatars drift while a panel was open. This
 * store fetches once, coalesces concurrent callers, and lets every surface
 * subscribe to the same snapshot.
 */
export async function refreshRoster(): Promise<void> {
  if (inflight) return inflight;
  inflight = (async () => {
    const [agentRes, teamRes, channelRes, takeoverRes] = await Promise.allSettled([
      api.agents.list(true),
      api.teams.list(),
      api.channels.list(false),
      api.browser.takeovers('', 'pending'),
    ]);

    if (agentRes.status === 'fulfilled') {
      emit({
        agents: (agentRes.value.agents || []).filter((agent) => Boolean(agent.id)),
        error: null,
      });
    } else {
      emit({ error: errorText(agentRes.reason, 'Could not load your team.') });
    }
    if (teamRes.status === 'fulfilled') emit({ teams: teamRes.value.teams || [] });
    if (channelRes.status === 'fulfilled') {
      emit({ channels: (channelRes.value.channels || []) as unknown as Channel[] });
    }
    if (takeoverRes.status === 'fulfilled') {
      emit({ takeovers: (takeoverRes.value.takeovers || []) as unknown as BrowserTakeover[] });
    }
    emit({ loading: false, loadedAt: Date.now() });
  })().finally(() => {
    inflight = null;
  });
  return inflight;
}

export function subscribeRoster(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getRosterSnapshot(): AgentRosterSnapshot {
  return snapshot;
}

export function useAgentRosterSnapshot(): AgentRosterSnapshot {
  return useSyncExternalStore(subscribeRoster, getRosterSnapshot, getRosterSnapshot);
}

/** Agents that belong in the rail (not hidden). Disabled agents stay visible. */
export function activeRosterAgents(agents: AgentListItem[]): AgentListItem[] {
  return agents.filter((agent) => !agent.hidden_at);
}

export function hiddenRosterAgents(agents: AgentListItem[]): AgentListItem[] {
  return agents.filter((agent) => Boolean(agent.hidden_at));
}
