import { useEffect } from 'react';
import type { AgentListItem, BrowserTakeover, Channel, Team } from '../../../types';
import {
  activeRosterAgents,
  hiddenRosterAgents,
  refreshRoster,
  useAgentRosterSnapshot,
} from '../rosterStore';

interface Roster {
  /** Every agent, including disabled and hidden ones. */
  allAgents: AgentListItem[];
  /** Agents shown in the rail (hidden agents excluded). */
  agents: AgentListItem[];
  hiddenAgents: AgentListItem[];
  teams: Team[];
  channels: Channel[];
  takeovers: BrowserTakeover[];
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
}

/**
 * One roster for the Agents rail. The Chat surface, HQ, Settings drawer and
 * Work surface all read the same store so names and avatars never drift.
 */
export function useAgentRoster(): Roster {
  const snapshot = useAgentRosterSnapshot();

  useEffect(() => {
    void refreshRoster();
    const timer = window.setInterval(() => void refreshRoster(), 60_000);
    const onChanged = () => void refreshRoster();
    const onFocus = () => void refreshRoster();
    window.addEventListener('palimind:agents-changed', onChanged);
    window.addEventListener('palimind:browser-takeover', onChanged);
    window.addEventListener('focus', onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('palimind:agents-changed', onChanged);
      window.removeEventListener('palimind:browser-takeover', onChanged);
      window.removeEventListener('focus', onFocus);
    };
  }, []);

  return {
    allAgents: snapshot.agents,
    agents: activeRosterAgents(snapshot.agents),
    hiddenAgents: hiddenRosterAgents(snapshot.agents),
    teams: snapshot.teams,
    channels: snapshot.channels,
    takeovers: snapshot.takeovers,
    loading: snapshot.loading,
    error: snapshot.error,
    refresh: refreshRoster,
  };
}
