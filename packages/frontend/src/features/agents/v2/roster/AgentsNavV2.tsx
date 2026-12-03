import { useEffect, useMemo, useState } from 'react';
import { useApp } from '../../../../AppContext';
import { StatusMark } from '../../../../ui/StatusMark';
import {
  connectEvents,
  ensureAgentsLoaded,
  openGroup,
  openNewAgent,
  openNewGroup,
  openIndex,
  openWork,
  refreshGroups,
  selectAgent,
  useAgentsV2,
} from '../store/agentsStore';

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

  const open = (agentId: string) => {
    setActiveView('agents');
    void selectAgent(agentId);
  };

  const working = state.agents.filter((agent) => agent.status === 'working').length;

  return (
    <div className="a2-nav">
      <div className="a2-nav__head">
        <button type="button" className="a2-nav__room" onClick={() => {
          setActiveView('agents');
          openIndex();
        }}>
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

      <input
        className="a2-nav__search"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Search agents"
        aria-label="Search agents"
      />

      <div className="a2-nav__list" role="list">
        {agents.map((agent) => {
          const active = state.route.view === 'agent' && state.route.agentId === agent.id;
          return (
            <button
              key={agent.id}
              type="button"
              role="listitem"
              className={`a2-nav__agent${active ? ' is-active' : ''}`}
              onClick={() => open(agent.id)}
            >
              <span className="a2-nav__agent-top">
                <StatusMark status={agent.status} size={12} />
                <span className="a2-nav__name">{agent.display_name || agent.name}</span>
              </span>
              <span className="a2-nav__meta">
                {agent.current_task?.title
                  ? agent.current_task.title
                  : agent.role || 'Ready for work'}
              </span>
            </button>
          );
        })}
      </div>

      {!state.loading && agents.length === 0 && (
        <p className="a2-nav__empty">
          {state.agents.length === 0 ? 'No agents yet.' : 'No matches.'}
        </p>
      )}

      {state.groups.length > 0 && (
        <div className="a2-nav__groups">
          <p className="a2-nav__section">Groups</p>
          {state.groups.map((group) => (
            <button
              key={group.id}
              type="button"
              className={`a2-nav__agent${
                state.route.view === 'group' && state.route.groupId === group.id ? ' is-active' : ''
              }`}
              onClick={() => {
                setActiveView('agents');
                void openGroup(group.id);
              }}
            >
              <span className="a2-nav__agent-top">
                <span className="a2-nav__name">{group.name}</span>
                <span className="a2-mono">{group.kind}</span>
              </span>
              <span className="a2-nav__meta">
                {group.members.length} members · {group.task_count} tasks
              </span>
            </button>
          ))}
        </div>
      )}

      <div className="a2-nav__foot">
        <button type="button" className="a2-nav__link" onClick={() => {
          setActiveView('agents');
          openIndex();
        }}>
          Control room
        </button>
        <button type="button" className="a2-nav__link" onClick={() => {
          setActiveView('agents');
          openWork();
        }}>
          All work
        </button>
        <button type="button" className="a2-nav__link" onClick={() => openNewGroup()}>
          New group
        </button>
        <button type="button" className="a2-nav__link" onClick={() => openNewAgent()}>
          New agent
        </button>
        <span className={`a2-nav__wire${state.connected ? ' is-on' : ''}`}>
          {state.connected ? 'Live' : 'Reconnecting'}
        </span>
      </div>
    </div>
  );
}
