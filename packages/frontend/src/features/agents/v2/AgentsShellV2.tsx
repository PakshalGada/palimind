import { useEffect } from 'react';
import AgentIndexV2 from './AgentIndexV2';
import AgentViewV2 from './agent/AgentViewV2';
import NewAgentDialog from './components/NewAgentDialog';
import WorkSurfaceV2 from './work/WorkSurfaceV2';
import { connectEvents, ensureAgentsLoaded, refreshControlRoom, useAgentsV2 } from './store/agentsStore';
import './agents-v2.css';

export default function AgentsShellV2() {
  const state = useAgentsV2();

  useEffect(() => {
    void ensureAgentsLoaded();
    void refreshControlRoom();
    connectEvents();
  }, []);

  return (
    <div className="a2-shell">
      {state.route.view === 'work' ? (
        <WorkSurfaceV2 />
      ) : state.route.view === 'agent' ? (
        <AgentViewV2 />
      ) : (
        <AgentIndexV2 />
      )}
      <NewAgentDialog />
    </div>
  );
}
