import { useEffect, useMemo, useState, type MouseEvent } from 'react';
import {
  Bot,
  EyeOff,
  Hash,
  House,
  MessageSquare,
  MoreHorizontal,
  Pin,
  Play,
  Plus,
  RotateCcw,
  Search,
  Settings2,
  Square,
  Users,
} from 'lucide-react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import AgentAvatar from '../../components/AgentAvatar';
import ContextMenu from '../../components/ContextMenu';
import { useConfirm } from '../../components/ConfirmDialog';
import { StatusMark } from '../../ui/StatusMark';
import { botStateFor } from '../../bots/config';
import type { AgentListItem } from '../../types';
import { useAgentRoster } from './hooks/useAgentRoster';
import './ConversationRail.css';
import './AgentsNav.css';

type MenuState = {
  x: number;
  y: number;
  agent: AgentListItem;
};

type StatusFilter = 'all' | 'working' | 'waiting' | 'scheduled' | 'idle';

const STATUS_FILTERS: { id: StatusFilter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'working', label: 'Working' },
  { id: 'waiting', label: 'Waiting' },
  { id: 'scheduled', label: 'Sched.' },
  { id: 'idle', label: 'Idle' },
];

const PIN_KEY = 'palimind:agent-pins';

function readPins(): string[] {
  try {
    const raw = localStorage.getItem(PIN_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string') : [];
  } catch {
    return [];
  }
}

function writePins(ids: string[]): void {
  try {
    localStorage.setItem(PIN_KEY, JSON.stringify(ids));
  } catch {
    // storage is optional
  }
}

function relTime(ts?: number | null): string {
  if (!ts) return '';
  const diff = Date.now() / 1000 - ts;
  if (diff < 0) {
    const ahead = Math.abs(diff);
    if (ahead < 60) return 'soon';
    if (ahead < 3600) return `in ${Math.floor(ahead / 60)}m`;
    if (ahead < 86400) return `in ${Math.floor(ahead / 3600)}h`;
    return `in ${Math.floor(ahead / 86400)}d`;
  }
  if (diff < 60) return 'now';
  if (diff < 3600) return `${Math.floor(diff / 60)}m`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h`;
  return `${Math.floor(diff / 86400)}d`;
}

function statusLabel(agent: AgentListItem): string {
  if (agent.running || (agent.active_runs || 0) > 0) return 'working';
  if (agent.enabled === false) return 'off';
  return '';
}

export default function AgentsNav() {
  const {
    selectedAgentId,
    selectedTeamId,
    selectedChannelId,
    setSelectedAgentId,
    setSelectedTeamId,
    setSelectedChannelId,
    agentsView,
    setAgentsView,
    inbox,
    overview,
    sessions,
    activeSessionId,
    setSessions,
    setActiveSessionId,
    addToast,
    setSidebarCollapsed,
  } = useApp();
  const { agents, hiddenAgents, teams, channels, takeovers, loading, error, refresh } = useAgentRoster();
  const confirm = useConfirm();
  const [query, setQuery] = useState('');
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [newMenu, setNewMenu] = useState<{ x: number; y: number } | null>(null);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [pins, setPins] = useState<string[]>(() => readPins());
  const [sections, setSections] = useState<{ id: string; name: string; sort_order?: number }[]>([]);

  useEffect(() => {
    const load = () =>
      api.agents.sections
        .list()
        .then((data) => setSections(data.sections || []))
        .catch(() => setSections([]));
    void load();
    window.addEventListener('palimind:agents-changed', load);
    return () => window.removeEventListener('palimind:agents-changed', load);
  }, []);

  const statusById = useMemo(() => {
    const map = new Map<string, string>();
    for (const item of overview?.agents ?? []) map.set(item.id, item.status);
    return map;
  }, [overview]);

  const previewById = useMemo(() => {
    const map = new Map<string, string>();
    for (const run of overview?.recent ?? []) {
      if (run.target_type === 'agent' && !map.has(run.target_id)) {
        map.set(run.target_id, (run.input || run.output || '').replace(/\s+/g, ' ').slice(0, 80));
      }
    }
    return map;
  }, [overview]);

  const togglePin = (agentId: string) => {
    setPins((current) => {
      const next = current.includes(agentId)
        ? current.filter((id) => id !== agentId)
        : [...current, agentId];
      writePins(next);
      return next;
    });
  };

  const onNavigate = () => {
    if (typeof window !== 'undefined' && window.matchMedia('(max-width: 900px)').matches) {
      setSidebarCollapsed(true);
    }
  };

  const quickRun = (agent: AgentListItem) => {
    window.dispatchEvent(
      new CustomEvent('palimind:run-agent', { detail: { agentId: agent.id } }),
    );
  };

  const quickStop = async (agent: AgentListItem) => {
    try {
      await api.agents.cancel(agent.id);
      window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not stop the run', { tone: 'error' });
    }
  };

  const q = query.trim().toLowerCase();
  const activeAgents = useMemo(
    () =>
      agents
        .filter((agent) => agent.enabled !== false)
        .filter((agent) => {
          if (q) {
            const haystack = `${agent.display_name || ''} ${agent.name} ${agent.title || ''}`;
            if (!haystack.toLowerCase().includes(q)) return false;
          }
          if (statusFilter !== 'all') {
            const status = statusById.get(agent.id) || (agent.running ? 'working' : 'idle');
            if (status !== statusFilter) return false;
          }
          return true;
        })
        .sort((a, b) => {
          const pinned = Number(pins.includes(b.id)) - Number(pins.includes(a.id));
          if (pinned !== 0) return pinned;
          return (b.last_run_at || 0) - (a.last_run_at || 0);
        }),
    [agents, pins, q, statusById, statusFilter],
  );

  const disabledAgents = useMemo(
    () =>
      agents
        .filter((agent) => agent.enabled === false)
        .filter((agent) => {
          if (!q) return true;
          return `${agent.display_name || ''} ${agent.name} ${agent.title || ''}`
            .toLowerCase()
            .includes(q);
        }),
    [agents, q],
  );

  const groupedAgents = useMemo(() => {
    const pending = new Map<string, AgentListItem[]>();
    for (const agent of activeAgents) {
      const sectionId = agent.section_id || '';
      const list = pending.get(sectionId) || [];
      list.push(agent);
      pending.set(sectionId, list);
    }
    const groups = sections
      .slice()
      .sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0))
      .map((section) => ({
        id: section.id,
        name: section.name,
        agents: pending.get(section.id) || [],
      }))
      .filter((group) => group.agents.length > 0);
    const unassigned = pending.get('') || [];
    if (unassigned.length > 0) groups.push({ id: '', name: 'Direct', agents: unassigned });
    return groups;
  }, [activeAgents, sections]);

  const filteredTeams = useMemo(
    () =>
      teams.filter((team) =>
        !q ? true : `${team.display_name || ''} ${team.name} ${team.description || ''}`.toLowerCase().includes(q),
      ),
    [teams, q],
  );
  const filteredChannels = useMemo(
    () => channels.filter((channel) => (!q ? true : channel.name.toLowerCase().includes(q))),
    [channels, q],
  );

  const needsYou = inbox.length + takeovers.length;
  const showHq = agentsView === 'hq';

  const selectHq = () => {
    setSelectedAgentId(null);
    setSelectedTeamId(null);
    setSelectedChannelId(null);
    setAgentsView('hq');
    onNavigate();
  };

  const selectAgent = (id: string) => {
    setSelectedTeamId(null);
    setSelectedChannelId(null);
    setSelectedAgentId(id);
    setAgentsView('chat');
    onNavigate();
  };

  const selectTeam = (id: string) => {
    setSelectedChannelId(null);
    setSelectedAgentId(null);
    setSelectedTeamId(id);
    setAgentsView('chat');
    onNavigate();
  };

  const selectChannel = (id: string) => {
    setSelectedTeamId(null);
    setSelectedAgentId(null);
    setSelectedChannelId(id);
    setAgentsView('chat');
    onNavigate();
  };

  const openInbox = () => window.dispatchEvent(new CustomEvent('palimind:open-inbox'));
  const newAgent = () => window.dispatchEvent(new CustomEvent('palimind:new-agent'));
  const newTeam = () => window.dispatchEvent(new CustomEvent('palimind:new-team'));
  const newChannel = () => window.dispatchEvent(new CustomEvent('palimind:new-channel'));

  const openProfile = (agent: AgentListItem) => {
    setSelectedAgentId(agent.id);
    window.dispatchEvent(
      new CustomEvent('palimind:open-agent-profile', { detail: { agentId: agent.id } }),
    );
    onNavigate();
  };

  const hideAgent = async (agent: AgentListItem) => {
    try {
      await api.agents.hide(agent.id);
      if (selectedAgentId === agent.id) setSelectedAgentId(null);
      await refresh();
      addToast('Agent hidden', { tone: 'success' });
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not hide the agent', { tone: 'error' });
    }
  };

  const restoreAgent = async (agent: AgentListItem) => {
    try {
      await api.agents.restore(agent.id);
      await refresh();
      addToast('Agent restored', { tone: 'success' });
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not restore the agent', { tone: 'error' });
    }
  };

  const deleteAgent = async (agent: AgentListItem) => {
    const ok = await confirm(
      `Delete agent "${agent.display_name || agent.name}"? This removes its memory, chats and runs.`,
      { title: 'Delete agent', confirmLabel: 'Delete', danger: true },
    );
    if (!ok) return;
    try {
      await api.agents.remove(agent.id);
      if (selectedAgentId === agent.id) setSelectedAgentId(null);
      await refresh();
    } catch {
      // best effort
    }
  };

  const showMenu = (event: MouseEvent, agent: AgentListItem) => {
    event.preventDefault();
    event.stopPropagation();
    setMenu({ x: event.clientX, y: event.clientY, agent });
  };

  const applySessions = (data: {
    sessions?: unknown[];
    active_session_id?: string;
    error?: string;
  }) => {
    if (data.error) {
      addToast(data.error, { tone: 'error' });
      return;
    }
    if (data.sessions) setSessions(data.sessions as typeof sessions);
    if (data.active_session_id) setActiveSessionId(data.active_session_id);
  };

  const newChat = async () => {
    if (!selectedAgentId) return;
    try {
      applySessions(await api.sessions.new('New chat', `agent:${selectedAgentId}`));
      setAgentsView('chat');
      onNavigate();
    } catch {
      addToast('Could not create a new chat.', { tone: 'error' });
    }
  };

  const openChat = async (sessionId: string) => {
    if (!selectedAgentId) return;
    try {
      applySessions(await api.sessions.setActive(sessionId, `agent:${selectedAgentId}`));
      setAgentsView('chat');
      onNavigate();
    } catch {
      addToast('Could not open that chat.', { tone: 'error' });
    }
  };

  return (
    <div className={`ag-rail ag-rail--embedded${showHq ? ' is-hq' : ''}`} aria-label="Agents and conversations">
      <div className="ag-nav">
        <button
          type="button"
          className={`ag-nav__hq${showHq ? ' is-active' : ''}`}
          aria-current={showHq ? 'page' : undefined}
          onClick={selectHq}
        >
          <House size={15} />
          <span>Agent HQ</span>
          {needsYou > 0 && <span className="ag-nav__badge">{needsYou}</span>}
        </button>

        <div className="ag-nav__head">
          <label className="ag-rail__search">
            <Search size={13} />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search agents, teams, channels"
              aria-label="Search conversations"
            />
          </label>
          <button
            type="button"
            className="ag-rail__new"
            title="New"
            aria-label="New agent, team or channel"
            onClick={(event) => {
              const rect = event.currentTarget.getBoundingClientRect();
              setNewMenu({ x: Math.max(8, rect.right - 170), y: rect.bottom + 4 });
            }}
          >
            <Plus size={15} />
          </button>
        </div>

        <div className="ag-rail__filters" role="tablist" aria-label="Filter agents by status">
          {STATUS_FILTERS.map((filter) => (
            <button
              key={filter.id}
              type="button"
              role="tab"
              aria-selected={statusFilter === filter.id}
              className={statusFilter === filter.id ? 'is-on' : ''}
              onClick={() => setStatusFilter(filter.id)}
            >
              {filter.label}
            </button>
          ))}
        </div>
      </div>

      {needsYou > 0 && (
        <button type="button" className="ag-rail__needs" onClick={openInbox}>
          <span className="ag-rail__needs-dot">
            <StatusMark status="waiting" size={14} />
          </span>
          <span className="ag-rail__needs-text">
            {needsYou} waiting on you
            {takeovers.length > 0 ? ' · browser' : ''}
          </span>
          <span className="ag-rail__count">{needsYou}</span>
        </button>
      )}

      <div className="ag-rail__scroll">
        {loading && agents.length === 0 && (
          <p className="ag-nav__empty-text">Loading your team…</p>
        )}
        {error && agents.length === 0 && (
          <div className="ag-nav__error" role="alert">
            <span>{error}</span>
            <button type="button" onClick={() => void refresh()}>
              Retry
            </button>
          </div>
        )}

        {groupedAgents.length > 0 && (
          <section className="ag-rail__section" aria-label="Direct agent chats">
            {groupedAgents.map((group) => (
              <div key={group.id || 'direct'} className="ag-rail__group">
                <div className="ag-rail__section-head">{group.name}</div>
                {group.agents.map((agent) => {
                  const status = statusLabel(agent);
                  const active =
                    selectedAgentId === agent.id && agentsView === 'chat' && !selectedTeamId && !selectedChannelId;
                  return (
                    <div
                      key={agent.id}
                      className={`ag-rail__row${active ? ' is-active' : ''}`}
                      role="group"
                      onContextMenu={(event) => showMenu(event, agent)}
                    >
                      <button
                        type="button"
                        className="ag-rail__row-main"
                        onClick={() => selectAgent(agent.id)}
                      >
                        <AgentAvatar
                          config={agent.avatar_config}
                          type={agent.avatar_type === 'upload' ? 'upload' : 'bot'}
                          upload={agent.avatar_upload}
                          state={botStateFor(agent)}
                          size={26}
                        />
                        <span className="ag-rail__row-body">
                          <span className="ag-rail__row-name">
                            {pins.includes(agent.id) && <Pin size={10} className="ag-rail__pin" />}
                            {agent.display_name || agent.name}
                          </span>
                          <span className={`ag-rail__row-meta${status ? ' is-live' : ''}`}>
                            {status === 'working'
                              ? 'working…'
                              : previewById.get(agent.id) || agent.title || `@${agent.name}`}
                          </span>
                        </span>
                        <span className="ag-rail__row-trail">
                          {status === 'working' && <StatusMark status="running" size={14} />}
                          {(agent.unread_count || 0) > 0 && (
                            <span className="ag-rail__unread" aria-label={`${agent.unread_count} unread`}>
                              {agent.unread_count}
                            </span>
                          )}
                          <span>{relTime(agent.last_run_at)}</span>
                        </span>
                      </button>
                      <span className="ag-rail__quick">
                        {status === 'working' ? (
                          <button
                            type="button"
                            title="Stop run"
                            aria-label={`Stop ${agent.name}`}
                            onClick={(event) => {
                              event.stopPropagation();
                              void quickStop(agent);
                            }}
                          >
                            <Square size={12} />
                          </button>
                        ) : (
                          <button
                            type="button"
                            title="Run now"
                            aria-label={`Run ${agent.name}`}
                            onClick={(event) => {
                              event.stopPropagation();
                              void quickRun(agent);
                            }}
                          >
                            <Play size={12} />
                          </button>
                        )}
                        <button
                          type="button"
                          className="ag-rail__row-menu"
                          aria-label={`Options for ${agent.name}`}
                          onClick={(event) => {
                            event.stopPropagation();
                            showMenu(event, agent);
                          }}
                        >
                          <MoreHorizontal size={14} />
                        </button>
                      </span>
                    </div>
                  );
                })}
              </div>
            ))}
          </section>
        )}

        {disabledAgents.length > 0 && (
          <section className="ag-rail__section" aria-label="Disabled agents">
            <div className="ag-rail__section-head">Disabled</div>
            {disabledAgents.map((agent) => (
              <button
                key={agent.id}
                type="button"
                className={`ag-rail__row${selectedAgentId === agent.id && agentsView === 'chat' ? ' is-active' : ''}`}
                onClick={() => selectAgent(agent.id)}
              >
                <AgentAvatar
                  config={agent.avatar_config}
                  type={agent.avatar_type === 'upload' ? 'upload' : 'bot'}
                  upload={agent.avatar_upload}
                  size={24}
                />
                <span className="ag-rail__row-body">
                  <span className="ag-rail__row-name">{agent.display_name || agent.name}</span>
                  <span className="ag-rail__row-meta">disabled</span>
                </span>
              </button>
            ))}
          </section>
        )}

        {hiddenAgents.length > 0 && (
          <section className="ag-rail__section" aria-label="Hidden agents">
            <div className="ag-rail__section-head">
              <span>Hidden</span>
              <EyeOff size={11} />
            </div>
            {hiddenAgents.map((agent) => (
              <button
                key={agent.id}
                type="button"
                className="ag-rail__row ag-rail__row--muted"
                onClick={() => void restoreAgent(agent)}
                title={`Restore ${agent.display_name || agent.name}`}
              >
                <RotateCcw size={13} className="ag-rail__row-icon" />
                <span className="ag-rail__row-body">
                  <span className="ag-rail__row-name">{agent.display_name || agent.name}</span>
                  <span className="ag-rail__row-meta">hidden · click to restore</span>
                </span>
              </button>
            ))}
          </section>
        )}

        {selectedAgentId && agentsView !== 'profile' && sessions.length > 0 && (
          <section className="ag-rail__section" aria-label="Chats for this agent">
            <div className="ag-rail__section-head">
              <span>Chats</span>
              <button type="button" title="New chat" aria-label="New chat" onClick={() => void newChat()}>
                <Plus size={12} />
              </button>
            </div>
            {sessions.map((session) => (
              <button
                key={session.id}
                type="button"
                className={`ag-rail__row ag-rail__row--chat${session.id === activeSessionId && agentsView === 'chat' ? ' is-active' : ''}`}
                onClick={() => void openChat(session.id)}
                title={session.name}
              >
                <MessageSquare size={13} className="ag-rail__row-icon" />
                <span className="ag-rail__row-body">
                  <span className="ag-rail__row-name">{session.name || 'Untitled'}</span>
                </span>
              </button>
            ))}
          </section>
        )}

        {filteredTeams.length > 0 && (
          <section className="ag-rail__section" aria-label="Team chats">
            <div className="ag-rail__section-head">
              <span>Teams</span>
              <button type="button" title="New team" aria-label="New team" onClick={newTeam}>
                <Plus size={12} />
              </button>
            </div>
            {filteredTeams.map((team) => (
              <button
                key={team.id}
                type="button"
                className={`ag-rail__row${selectedTeamId === team.id && agentsView === 'chat' ? ' is-active' : ''}`}
                onClick={() => selectTeam(team.id)}
              >
                <span className="ag-rail__team-avatar">
                  {team.members.slice(0, 2).map((member) => {
                    const agent = member.agent;
                    return (
                      <AgentAvatar
                        key={member.agent_id}
                        config={agent?.avatar_config}
                        upload={agent?.avatar_upload}
                        type={agent?.avatar_type === 'upload' ? 'upload' : 'bot'}
                        size={19}
                      />
                    );
                  })}
                  {team.members.length === 0 && <Users size={18} />}
                </span>
                <span className="ag-rail__row-body">
                  <span className="ag-rail__row-name">{team.display_name || team.name}</span>
                  <span className="ag-rail__row-meta">
                    {team.members.length} members{team.running ? ' · working' : ''}
                  </span>
                </span>
                {team.running && <StatusMark status="running" size={14} />}
              </button>
            ))}
          </section>
        )}

        {filteredChannels.length > 0 && (
          <section className="ag-rail__section" aria-label="Channel chats">
            <div className="ag-rail__section-head">
              <span>Channels</span>
              <button type="button" title="New channel" aria-label="New channel" onClick={newChannel}>
                <Plus size={12} />
              </button>
            </div>
            {filteredChannels.map((channel) => (
              <button
                key={channel.id}
                type="button"
                className={`ag-rail__row${selectedChannelId === channel.id && agentsView === 'chat' ? ' is-active' : ''}`}
                onClick={() => selectChannel(channel.id)}
              >
                <span className="ag-rail__channel-icon">
                  <Hash size={16} />
                </span>
                <span className="ag-rail__row-body">
                  <span className="ag-rail__row-name">{channel.name}</span>
                  <span className="ag-rail__row-meta">{channel.member_count || 0} members</span>
                </span>
              </button>
            ))}
          </section>
        )}

        {!q && !loading && activeAgents.length === 0 && disabledAgents.length === 0 && filteredTeams.length === 0 && filteredChannels.length === 0 && (
          <div className="ag-rail__empty">
            <Bot size={20} />
            <p>No agents yet.</p>
            <button type="button" onClick={newAgent}>
              Create your first agent
            </button>
          </div>
        )}
        {q && activeAgents.length === 0 && disabledAgents.length === 0 && filteredTeams.length === 0 && filteredChannels.length === 0 && (
          <p className="ag-rail__empty-text">Nothing matches “{query}”.</p>
        )}
      </div>

      <div className="ag-rail__foot">
        <button type="button" onClick={openInbox}>
          <Users size={14} />
          Inbox
          {needsYou > 0 && <span className="ag-rail__count">{needsYou}</span>}
        </button>
        <button
          type="button"
          onClick={() => window.dispatchEvent(new CustomEvent('palimind:open-agents-settings'))}
        >
          <Settings2 size={14} />
          Settings
        </button>
      </div>

      {menu && (
        <ContextMenu
          x={menu.x}
          y={menu.y}
          onClose={() => setMenu(null)}
          items={[
            {
              label: pins.includes(menu.agent.id) ? 'Unpin' : 'Pin to top',
              action: () => togglePin(menu.agent.id),
            },
            { label: 'Profile', action: () => openProfile(menu.agent) },
            {
              label: 'Files',
              action: () => {
                setSelectedAgentId(menu.agent.id);
                window.dispatchEvent(new CustomEvent('palimind:open-agent-files'));
              },
            },
            {
              label: 'Run now',
              action: () => {
                void quickRun(menu.agent);
              },
            },
            ...sections.map((section) => ({
              label: `Move to ${section.name}`,
              action: () => {
                void api.agents.sections.assign(section.id, menu.agent.id).then(() => {
                  window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
                });
              },
            })),
            {
              label: 'No section',
              action: () => {
                void api.agents.sections.assign('', menu.agent.id).then(() => {
                  window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
                });
              },
            },
            {
              label: 'Hide agent',
              action: () => void hideAgent(menu.agent),
            },
            {
              label: 'Delete agent',
              action: () => void deleteAgent(menu.agent),
              isDanger: true,
            },
          ]}
        />
      )}
      {newMenu && (
        <ContextMenu
          x={newMenu.x}
          y={newMenu.y}
          onClose={() => setNewMenu(null)}
          items={[
            { label: 'New agent', action: newAgent },
            { label: 'New team', action: newTeam },
            { label: 'New channel', action: newChannel },
          ]}
        />
      )}
    </div>
  );
}
