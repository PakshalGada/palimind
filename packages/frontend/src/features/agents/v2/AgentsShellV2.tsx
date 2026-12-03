import { useEffect } from 'react';
import AgentIndexV2 from './AgentIndexV2';
import AgentViewV2 from './agent/AgentViewV2';
import NewAgentDialog from './components/NewAgentDialog';
import WorkSurfaceV2 from './work/WorkSurfaceV2';
import GroupViewV2 from './group/GroupViewV2';
import NewGroupDialog from './group/NewGroupDialog';
import { connectEvents, ensureAgentsLoaded, refreshControlRoom, refreshGroups, useAgentsV2 } from './store/agentsStore';
import './agents-v2.css';

export default function AgentsShellV2() {
  const state = useAgentsV2();

  useEffect(() => {
    void ensureAgentsLoaded();
    void refreshControlRoom();
    void refreshGroups();
    connectEvents();
  }, []);

  return (
    <div className="a2-shell">
      {state.route.view === 'work' ? (
        <WorkSurfaceV2 />
      ) : state.route.view === 'group' && state.route.groupId ? (
        <GroupViewV2 groupId={state.route.groupId} />
      ) : state.route.view === 'agent' ? (
        <AgentViewV2 />
      ) : (
        <AgentIndexV2 />
      )}
      <NewAgentDialog />
      <NewGroupDialog />
    </div>
  );
}
