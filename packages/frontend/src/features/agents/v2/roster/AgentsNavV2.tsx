import { useEffect, useMemo, useState } from 'react';
import { useApp } from '../../../../AppContext';
import { StatusMark } from '../../../../ui/StatusMark';
import AgentBotAvatar from '../components/AgentBotAvatar';
import {
  connectEvents,
  ensureAgentsLoaded,
  openGroup,
  openIndex,
  openNewAgent,
  refreshGroups,
  selectAgent,
  useAgentsV2,
} from '../store/agentsStore';

/**
 * The Agent OS v2 roster, rendered as its own column beside the collapsed app
 * rail. Deliberately minimal: avatar, name, one live line, and the few groups
 * that carry a decision. Navigation and management live in the control room
 * and the agent itself, not in this rail.
 */
export default function AgentsNavV2() {
  const { setActiveView } = useApp();
  const state = useAgentsV2();
  const [query, setQuery] = useState('');

  useEffect(() => {
    void ensureAgentsLoaded();
    void refreshGroups();
    connectEvents();
  }, []);

  const agents = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return state.agents;
    return state.agents.filter((agent) =>
      `${agent.display_name} ${agent.name} ${agent.role}`.toLowerCase().includes(needle),
    );
  }, [state.agents, query]);

  const pinned = useMemo(() => agents.filter((agent) => agent.pinned), [agents]);
  const unpinned = useMemo(() => agents.filter((agent) => !agent.pinned), [agents]);

  const sections = useMemo(() => {
    const buckets = new Map<string, typeof unpinned>();
    for (const agent of unpinned) {
      const key = (agent.section || '').trim();
      const list = buckets.get(key) || [];
      list.push(agent);
      buckets.set(key, list);
    }
    return [...buckets.entries()].map(([key, list]) => ({
      key: key || 'all',
      label: key ? key.replace(/[-_]+/g, ' ') : '',
      agents: list,
    }));
  }, [unpinned]);

  const working = state.agents.filter((agent) => agent.status === 'working').length;
  const needsYou = state.reviews.length;

  const open = (agentId: string) => {
    setActiveView('agents');
    void selectAgent(agentId);
  };

  const row = (agent: (typeof agents)[number]) => {
    const active = state.route.view === 'agent' && state.route.agentId === agent.id;
    const label = agent.display_name || agent.name;
    return (
      <button
        key={agent.id}
        type="button"
        className={`a2-nav__agent${active ? ' is-active' : ''}`}
        onClick={() => open(agent.id)}
        title={[label, agent.role, agent.status].filter(Boolean).join(' · ')}
        aria-current={active ? 'page' : undefined}
      >
        <span className="a2-nav__agent-avatar">
          <AgentBotAvatar avatar={agent.avatar} status={agent.status} size={28} />
          <span className="a2-nav__state">
            <StatusMark status={agent.status} size={9} />
          </span>
        </span>
        <span className="a2-nav__agent-copy">
          <span className="a2-nav__name">{label}</span>
          {agent.current_task?.title && (
            <span className="a2-nav__meta">{agent.current_task.title}</span>
          )}
        </span>
      </button>
    );
  };

  return (
    <div className="a2-nav">
      <div className="a2-nav__head">
        <button
          type="button"
          className="a2-nav__room"
          onClick={() => {
            setActiveView('agents');
            openIndex();
          }}
        >
          <span>Agents</span>
          {working > 0 && <span className="a2-nav__count">{working}</span>}
        </button>
        <button
          type="button"
          className="a2-nav__new"
          aria-label="New agent"
          title="New agent"
          onClick={() => openNewAgent()}
        >
          +
        </button>
      </div>

      {state.agents.length > 4 || query ? (
        <input
          className="a2-nav__search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search"
          aria-label="Search agents"
        />
      ) : null}

      {needsYou > 0 && (
        <button
          type="button"
          className="a2-nav__needs"
          onClick={() => {
            setActiveView('agents');
            openIndex();
          }}
        >
          <StatusMark status="waiting" size={10} />
          <span>{needsYou} need you</span>
        </button>
      )}

      {pinned.length > 0 && (
        <div className="a2-nav__group">
          <p className="a2-nav__section">Pinned</p>
          <div className="a2-nav__list">{pinned.map(row)}</div>
        </div>
      )}

      {sections.map((section) => (
        <div key={section.key} className="a2-nav__group">
          {section.label && <p className="a2-nav__section">{section.label}</p>}
          <div className="a2-nav__list">{section.agents.map(row)}</div>
        </div>
      ))}

      {!state.loading && agents.length === 0 && (
        <p className="a2-nav__empty">
          {state.agents.length === 0 ? 'No agents yet.' : 'No matches.'}
        </p>
      )}

      {state.groups.length > 0 && (
        <div className="a2-nav__group">
          <p className="a2-nav__section">Groups</p>
          {state.groups.map((group) => (
            <button
              key={group.id}
              type="button"
              className={`a2-nav__group-row${
                state.route.view === 'group' && state.route.groupId === group.id ? ' is-active' : ''
              }`}
              onClick={() => {
                setActiveView('agents');
                void openGroup(group.id);
              }}
            >
              <span className="a2-nav__name">{group.name}</span>
              <span className="a2-nav__group-count">{group.members.length}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
