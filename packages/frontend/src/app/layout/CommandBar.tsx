import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import { AppIcon } from '../../ui/AppIcon';
import BrandMark from '../../ui/BrandMark';
import { useAgentRosterSnapshot } from '../../features/agents/rosterStore';
import './CommandBar.css';

/**
 * The conversation title. It truncates with an ellipsis when it doesn't fit,
 * and on hover the full title scrolls back and forth (marquee) so long chat
 * names stay readable without a tooltip.
 */
function ConversationTitle({ text }: { text: string }) {
  const outerRef = useRef<HTMLSpanElement>(null);
  const trackRef = useRef<HTMLSpanElement>(null);
  const [distance, setDistance] = useState(0);
  const overflowing = distance > 2;

  useLayoutEffect(() => {
    const outer = outerRef.current;
    const track = trackRef.current;
    if (!outer || !track) return;
    const measure = () => {
      const next = Math.max(0, track.scrollWidth - outer.clientWidth);
      setDistance(next);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(outer);
    return () => observer.disconnect();
  }, [text]);

  return (
    <span
      ref={outerRef}
      className={`command-bar__title${overflowing ? ' is-overflowing' : ''}`}
      title={text}
    >
      <span className="command-bar__title-static">{text}</span>
      <span
        ref={trackRef}
        className="command-bar__title-track"
        aria-hidden="true"
        style={
          {
            '--marquee-distance': `${distance}px`,
            '--marquee-duration': `${Math.max(6, distance / 45)}s`,
          } as CSSProperties
        }
      >
        {text}
      </span>
    </span>
  );
}

export default function CommandBar() {
  const {
    activeView,
    sessions,
    activeSessionId,
    setCommandPaletteOpen,
    sidebarCollapsed,
    toggleSidebar,
    activeProjectId,
    activeProjectName,
    setActiveProjectId,
    setActiveProjectName,
    workbenchOpen,
    workbenchTab,
    toggleWorkbench,
    agentsView,
    selectedAgentId,
    selectedTeamId,
    selectedChannelId,
    browserOpen,
    setBrowserOpen,
    addToast,
  } = useApp();
  const roster = useAgentRosterSnapshot();
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    setPaused(false);
  }, [selectedAgentId]);

  const agent = selectedAgentId
    ? roster.agents.find((item) => item.id === selectedAgentId) ?? null
    : null;
  const team = selectedTeamId ? roster.teams.find((item) => item.id === selectedTeamId) ?? null : null;
  const channel = selectedChannelId
    ? roster.channels.find((item) => item.id === selectedChannelId) ?? null
    : null;

  const title =
    activeView === 'chat'
      ? sessions.find((s) => s.id === activeSessionId)?.name ?? null
      : activeView === 'agents'
        ? agentsView === 'hq'
          ? 'Agent HQ'
          : agent
            ? `${agent.display_name || agent.name}${agentsView === 'profile' ? ' · Settings' : ''}`
            : team
              ? team.display_name || team.name
              : channel
                ? `#${channel.name}`
                : null
        : null;

  const running = Boolean(agent && (agent.running || (agent.active_runs || 0) > 0));

  useEffect(() => {
    if (!running) setPaused(false);
  }, [running]);

  const togglePause = async () => {
    if (!agent) return;
    try {
      if (paused) await api.agents.resume(agent.id);
      else await api.agents.pause(agent.id);
      setPaused((value) => !value);
      window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not update the run', { tone: 'error' });
    }
  };

  const stop = async () => {
    if (!agent) return;
    try {
      await api.agents.cancel(agent.id);
      window.dispatchEvent(new CustomEvent('palimind:agents-changed'));
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not stop the run', { tone: 'error' });
    }
  };

  const agentActions =
    activeView === 'agents' && agentsView === 'chat' && agent ? (
      <>
        {running && (
          <>
            <button
              type="button"
              className="command-bar__icon"
              title={paused ? 'Resume run' : 'Pause run'}
              aria-label={paused ? 'Resume run' : 'Pause run'}
              onClick={() => void togglePause()}
            >
              <AppIcon name={paused ? 'play' : 'pause'} size={16} />
            </button>
            <button
              type="button"
              className="command-bar__icon"
              title="Stop run"
              aria-label="Stop run"
              onClick={() => void stop()}
            >
              <AppIcon name="stop" size={16} />
            </button>
          </>
        )}
        <button
          type="button"
          className="command-bar__icon"
          title="Find in conversation"
          aria-label="Find in conversation"
          onClick={() => window.dispatchEvent(new CustomEvent('palimind:agent-search'))}
        >
          <AppIcon name="search" size={16} />
        </button>
        <span className="command-bar__agent-model" title={`${agent.provider || 'ollama'} · ${agent.model || 'default model'}`}>
          {agent.provider === 'opencode' ? 'OpenCode' : 'Local'}
          <em>{agent.model || 'default'}</em>
        </span>
        <button
          type="button"
          className={`command-bar__icon${browserOpen ? ' is-on' : ''}`}
          title={browserOpen ? 'Hide browser' : 'Open browser'}
          aria-label={browserOpen ? 'Hide browser' : 'Open browser'}
          aria-pressed={browserOpen}
          onClick={() => setBrowserOpen(!browserOpen)}
        >
          <AppIcon name="globe" size={16} />
        </button>
        <button
          type="button"
          className="command-bar__icon"
          title="Agent files"
          aria-label="Agent files"
          onClick={() => window.dispatchEvent(new CustomEvent('palimind:open-agent-files'))}
        >
          <AppIcon name="folder" size={16} />
        </button>
        <button
          type="button"
          className="command-bar__icon"
          title="Agent profile"
          aria-label="Agent profile"
          onClick={() =>
            window.dispatchEvent(
              new CustomEvent('palimind:open-agent-profile', { detail: { agentId: agent.id } }),
            )
          }
        >
          <AppIcon name="settings" size={16} />
        </button>
      </>
    ) : null;

  return (
    <header className="command-bar" role="banner">
      <div className="command-bar__left">
        <div className="command-bar__brand">
          <BrandMark size={24} label="PaliMind" />
        </div>

        <nav className="command-bar__context" aria-label="Current context">
          {activeProjectId && (
            <span className="command-bar__project" title={activeProjectName ?? 'Active project'}>
              <AppIcon name="folder" size={16} />
              <span className="command-bar__project-name">
                {activeProjectName ?? 'Project'}
              </span>
              <button
                type="button"
                className="command-bar__project-leave"
                title="Leave project context"
                aria-label="Leave project context"
                onClick={() => {
                  setActiveProjectId(null);
                  setActiveProjectName(null);
                }}
              >
                ×
              </button>
            </span>
          )}
        </nav>

        <div className="command-bar__tools">
          <button
            type="button"
            className="command-bar__icon"
            onClick={() => setCommandPaletteOpen(true)}
            aria-label="Search or run a command"
            title="Search or run a command"
          >
            <AppIcon name="search" size={16} />
          </button>

          <button
            type="button"
            className="command-bar__icon"
            onClick={toggleSidebar}
            aria-label={sidebarCollapsed ? 'Open navigation' : 'Close navigation'}
            aria-pressed={!sidebarCollapsed}
            title={sidebarCollapsed ? 'Open navigation' : 'Close navigation'}
          >
            <AppIcon name="sidebar" size={16} />
          </button>
        </div>
      </div>

      <div className="command-bar__center">
        {title ? <ConversationTitle text={title} /> : null}
      </div>

      <div className="command-bar__right">
        {agentActions}
        <button
          type="button"
          className="command-bar__icon"
          title="Settings"
          aria-label="Open settings"
          onClick={() => window.dispatchEvent(new CustomEvent('palimind:open-settings'))}
        >
          <AppIcon name="settings" size={16} />
        </button>
        <button
          type="button"
          className={`command-bar__icon${workbenchOpen ? ' is-on' : ''}`}
          title={workbenchOpen ? `Hide ${workbenchTab}` : 'Open side panel'}
          aria-label={workbenchOpen ? 'Hide side panel' : 'Open side panel'}
          aria-pressed={workbenchOpen}
          onClick={() => toggleWorkbench(workbenchTab)}
        >
          <AppIcon name="panel-right" size={16} />
        </button>
      </div>
    </header>
  );
}
