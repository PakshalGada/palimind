import { useEffect, useRef } from 'react';
import { useApp } from '../../../AppContext';
import AgentIndexV2 from './AgentIndexV2';
import AgentViewV2 from './agent/AgentViewV2';
import AgentsNavV2 from './roster/AgentsNavV2';
import NewAgentDialog from './components/NewAgentDialog';
import GroupViewV2 from './group/GroupViewV2';
import NewGroupDialog from './group/NewGroupDialog';
import {
  connectEvents,
  ensureAgentsLoaded,
  lastAgentId,
  refreshGroups,
  refreshReviews,
  selectAgent,
  useAgentsV2,
} from './store/agentsStore';
import './agents-v2.css';

export default function AgentsShellV2() {
  const state = useAgentsV2();
  const { sidebarCollapsed, setSidebarCollapsed } = useApp();
  const wasCollapsed = useRef(sidebarCollapsed);

  useEffect(() => {
    // Agent OS is a two-column workspace: slim app rail + roster + content.
    // Collapse the app rail while this view is open, then put it back the way
    // the user had it when they leave.
    wasCollapsed.current = sidebarCollapsed;
    setSidebarCollapsed(true);
    return () => {
      if (wasCollapsed.current === false) setSidebarCollapsed(false);
    };
    // Mount/unmount only; the value is captured above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [setSidebarCollapsed]);

  useEffect(() => {
    void ensureAgentsLoaded();
    void refreshGroups();
    void refreshReviews();
    connectEvents();
  }, []);

  // WhatsApp-like landing: opening Agents resumes the last conversation (or
  // the first agent) instead of showing a dashboard.
  useEffect(() => {
    if (state.route.view !== 'index' || !state.loaded || state.agents.length === 0) return;
    const remembered = lastAgentId();
    const target =
      state.agents.find((agent) => agent.id === remembered) ?? state.agents[0];
    if (target) void selectAgent(target.id);
  }, [state.route.view, state.loaded, state.agents]);

  return (
    <div className="a2-shell">
      <aside className="a2-roster" aria-label="Agents">
        <AgentsNavV2 />
      </aside>
      <div className="a2-content">
        {state.route.view === 'group' && state.route.groupId ? (
          <GroupViewV2 groupId={state.route.groupId} />
        ) : state.route.view === 'agent' ? (
          <AgentViewV2 />
        ) : (
          <AgentIndexV2 />
        )}
      </div>
      <NewAgentDialog />
      <NewGroupDialog />
    </div>
  );
}
