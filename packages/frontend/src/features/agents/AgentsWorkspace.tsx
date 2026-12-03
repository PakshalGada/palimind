import { useEffect, useRef, useState } from 'react';
import { useApp } from '../../AppContext';
import ChatSurface from './ChatSurface';
import WorkSurface from './WorkSurface';
import SettingsDrawer from './SettingsDrawer';
import NewChannelModal from './NewChannelModal';
import AgentsInbox from './AgentsInbox';
import AgentWorkspacePanel from './AgentWorkspacePanel';
import AgentProfile from './AgentProfile';
import NewTeamModal from './NewTeamModal';
import RunNowDialog from './RunNowDialog';
import BrowserDock from './browser/BrowserDock';
import { useAgentRoster } from './hooks/useAgentRoster';
import './agentdesk.css';

/**
 * Agents workspace: the navigation lives in the global sidebar. This surface
 * renders Agent HQ, an individual agent conversation, or the browser dock.
 */
export default function AgentsWorkspace() {
  const {
    agentsView,
    setAgentsView,
    selectedAgentId,
    setSelectedAgentId,
    setSelectedTeamId,
    setSelectedChannelId,
    refreshInbox,
    refreshOverview,
    setAgentsSettingsOpen,
    agentsSettingsOpen,
    browserOpen,
    setBrowserOpen,
    inbox,
  } = useApp();
  const { allAgents, agents, teams, channels, takeovers, refresh } = useAgentRoster();
  const previousWaiting = useRef<number | null>(null);
  const [inboxOpen, setInboxOpen] = useState(false);
  const [teamModalOpen, setTeamModalOpen] = useState(false);
  const [channelModalOpen, setChannelModalOpen] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const [runAgentId, setRunAgentId] = useState<string | null>(null);

  useEffect(() => {
    void refreshOverview();
    void refreshInbox();
    const timer = window.setInterval(() => void refreshInbox(), 60_000);
    return () => window.clearInterval(timer);
  }, [refreshOverview, refreshInbox]);

  useEffect(() => {
    const waiting = inbox.length + takeovers.length;
    const previous = previousWaiting.current;
    previousWaiting.current = waiting;
    if (previous === null || waiting <= previous) return;
    if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return;
    try {
      new Notification('PaliMind agents need you', {
        body: `${waiting - previous} new item${waiting - previous === 1 ? '' : 's'} waiting in the Inbox.`,
        tag: 'palimind-agents-inbox',
      });
    } catch {
      // notifications are best-effort
    }
  }, [inbox.length, takeovers.length]);

  useEffect(() => {
    const onInbox = () => setInboxOpen(true);
    const onNewTeam = () => setTeamModalOpen(true);
    const onNewChannel = () => setChannelModalOpen(true);
    const onFiles = () => setFilesOpen(true);
    const onSettings = () => setAgentsSettingsOpen(true);
    const onBrowserActive = () => setBrowserOpen(true);
    const onProfile = (event: Event) => {
      const detail = (event as CustomEvent<{ agentId?: string }>).detail;
      if (!detail?.agentId) return;
      setSelectedAgentId(detail.agentId);
      setAgentsView('profile');
    };
    window.addEventListener('palimind:open-agent-profile', onProfile);
    const onRunAgent = (event: Event) => {
      const detail = (event as CustomEvent<{ agentId?: string }>).detail;
      if (detail?.agentId) setRunAgentId(detail.agentId);
    };
    window.addEventListener('palimind:run-agent', onRunAgent);
    window.addEventListener('palimind:open-inbox', onInbox);
    window.addEventListener('palimind:new-team', onNewTeam);
    window.addEventListener('palimind:new-channel', onNewChannel);
    window.addEventListener('palimind:open-agent-files', onFiles);
    window.addEventListener('palimind:open-agents-settings', onSettings);
    window.addEventListener('palimind:browser-active', onBrowserActive);
    return () => {
      window.removeEventListener('palimind:open-inbox', onInbox);
      window.removeEventListener('palimind:new-team', onNewTeam);
      window.removeEventListener('palimind:new-channel', onNewChannel);
      window.removeEventListener('palimind:open-agent-files', onFiles);
      window.removeEventListener('palimind:open-agents-settings', onSettings);
      window.removeEventListener('palimind:browser-active', onBrowserActive);
      window.removeEventListener('palimind:run-agent', onRunAgent);
      window.removeEventListener('palimind:open-agent-profile', onProfile);
    };
  }, [setAgentsSettingsOpen, setBrowserOpen, setSelectedAgentId, setAgentsView]);

  return (
    <div className="ag-shell">
      <div className="ag-surface">
        {agentsView === 'hq' ? (
          <WorkSurface agents={agents} teams={teams} />
        ) : agentsView === 'profile' ? (
          <AgentProfile agentId={selectedAgentId} />
        ) : (
          <ChatSurface
            agents={agents}
            teams={teams}
            channels={channels}
            takeovers={takeovers}
          />
        )}
        {agentsView === 'chat' && browserOpen && <BrowserDock agentId={selectedAgentId} />}
      </div>

      <AgentsInbox open={inboxOpen} onClose={() => setInboxOpen(false)} />
      <RunNowDialog
        agent={
          runAgentId ? allAgents.find((agent) => agent.id === runAgentId) ?? null : null
        }
        onClose={() => setRunAgentId(null)}
      />
      <AgentWorkspacePanel open={filesOpen} onClose={() => setFilesOpen(false)} />
      <SettingsDrawer
        open={agentsSettingsOpen}
        agents={agents}
        onClose={() => setAgentsSettingsOpen(false)}
      />
      <NewTeamModal
        open={teamModalOpen}
        onClose={() => setTeamModalOpen(false)}
        onCreated={(team) => {
          setTeamModalOpen(false);
          setAgentsView('chat');
          setSelectedChannelId(null);
          if (team) setSelectedTeamId(team.id);
          void refresh();
          void refreshOverview();
          window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
        }}
      />
      <NewChannelModal
        open={channelModalOpen}
        agents={agents}
        onClose={() => setChannelModalOpen(false)}
        onCreated={(id) => {
          setChannelModalOpen(false);
          setAgentsView('chat');
          setSelectedTeamId(null);
          setSelectedAgentId(null);
          setSelectedChannelId(id);
          void refresh();
        }}
      />
    </div>
  );
}
