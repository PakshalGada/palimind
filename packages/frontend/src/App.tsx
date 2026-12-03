import { Suspense, lazy, useEffect, useState } from 'react';
import { useApp } from './AppContext';
import { api } from './api';
import Sidebar from './components/Sidebar';
import ChatArea from './components/ChatArea';
import CompareModal from './components/CompareModal';
import DirectoryPicker from './components/DirectoryPicker';
import ToastContainer from './components/ToastContainer';
import SetupProgress from './components/SetupProgress';
import ShortcutsModal from './components/ShortcutsModal';
import CommandPalette from './components/CommandPalette';
import QuickAsk from './components/QuickAsk';
import AppLayout from './components/layout/AppLayout';
import ConnectionBanner from './components/layout/ConnectionBanner';
import ResponsiveSidebar from './components/layout/ResponsiveSidebar';
import SidePanel from './components/layout/SidePanel';
import { useCommandHandlers } from './commands/useCommand';
import { useKeyboardShortcuts } from './hooks/useKeyboardShortcuts';
import { useMotion } from './design/useMotion';
import { resolveScope } from './lib/scope';
import { speech } from './utils/speech';
import { getVoice, isAutoSpeakOn } from './utils/voicePrefs';
import { ChatStreamProvider } from './stream/ChatStream';
import { AGENTS_V2_ENABLED } from './features/agents/v2/flag';

const SettingsPage = lazy(() => import('./features/settings/SettingsPage'));
const KnowledgeGraph = lazy(() => import('./components/KnowledgeGraph'));
const AgentGraph = lazy(() => import('./components/AgentGraph'));
const SkillManager = lazy(() => import('./components/SkillManager'));
const PlanReview = lazy(() => import('./components/PlanReview'));
const ResearchPlanModal = lazy(() => import('./components/ResearchPlanModal'));
const TaskMonitor = lazy(() => import('./components/TaskMonitor'));
const AgentManager = lazy(() => import('./features/agents/AgentManager'));
const AgentsWorkspace = lazy(() => import('./features/agents/AgentsWorkspace'));
const AgentsShellV2 = lazy(() => import('./features/agents/v2/AgentsShellV2'));
const ProjectsView = lazy(() => import('./features/projects/ProjectsView'));
const ArtifactsView = lazy(() => import('./features/artifacts/ArtifactsView'));
const KnowledgeView = lazy(() => import('./features/knowledge/KnowledgeView'));

export default function App() {
  const {
    activeView,
    selectedAgentId,
    activeProjectId,
    activeField, setActiveField, setSessions, setActiveSessionId,
    setCurrentModel, setLlmSubMode, setOrchestratorModel, setWorkerModel,
    setIsIndexing, setIndexingStatus, setIsSpeaking,
    isRecording, isTranscribing, isSpeaking,
    setActiveView, setAgentsView, setAgentsWorkTab, setChatMode, theme, setTheme,
    chatMode,
    setCommandPaletteOpen, setShortcutsModalOpen,
    toggleSidebar, setArtifactPanelOpen,
    artifactPanelOpen,
    toggleWorkbench,
    shortcutOverrides, commandPaletteOpen,
  } = useApp();

  useKeyboardShortcuts({ overrides: shortcutOverrides, disabled: commandPaletteOpen });
  useMotion();

  // Deep links: #chat, #agents, #knowledge, #projects, #artifacts.
  // The view is reflected in the hash so a reload keeps context. Older
  // #research links are migrated to Projects and #home to Chat.
  useEffect(() => {
    const fromHash = () => {
      let value = window.location.hash.replace(/^#\/?/, '');
      if (value === 'research') {
        value = 'projects';
        window.history.replaceState(null, '', '#projects');
      } else if (value === 'home') {
        value = 'chat';
        window.history.replaceState(null, '', '#chat');
      }
      const views = ['chat', 'agents', 'knowledge', 'projects', 'artifacts'];
      const head = value.split('/')[0];
      if (views.includes(head)) setActiveView(head as typeof activeView);
    };
    fromHash();
    window.addEventListener('hashchange', fromHash);
    return () => window.removeEventListener('hashchange', fromHash);
  }, [setActiveView]);

  useEffect(() => {
    const hash = window.location.hash.replace(/^#\/?/, '');
    if (activeView === 'agents' && hash.startsWith('agents')) return;
    // A deep link to an agent is resolved by the routing effect above; don't
    // clobber it with the previous view while the state update is pending.
    if (activeView === 'chat' && hash.startsWith('agents/')) return;
    if (hash !== activeView) {
      window.history.replaceState(null, '', `#${activeView}`);
    }
  }, [activeView]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void import('./features/agents/AgentsWorkspace');
      void import('./features/knowledge/KnowledgeView');
      void import('./features/projects/ProjectsView');
      void import('./features/artifacts/ArtifactsView');
    }, 1200);
    return () => window.clearTimeout(timer);
  }, []);

  // Voice output. The speech singleton is mirrored into `isSpeaking` so the
  // app shell can style itself while talking, and finished replies are
  // spoken automatically for scopes where the per-agent toggle is on.
  useEffect(
    () => speech.subscribe((next) => setIsSpeaking(next.status !== 'idle')),
    [setIsSpeaking],
  );

  useEffect(() => {
    const onReply = (event: Event) => {
      const detail = (event as CustomEvent<{ text?: string; scope?: string }>).detail;
      const text = String(detail?.text ?? '');
      if (!text.trim() || !isAutoSpeakOn(detail?.scope)) return;
      speech.play(`auto:${Date.now()}`, text, getVoice(detail?.scope));
    };
    // A new user message stops any ongoing playback (barge-in).
    const onSent = () => speech.stop();
    window.addEventListener('palimind:assistant-reply', onReply);
    window.addEventListener('palimind:message-sent', onSent);
    return () => {
      window.removeEventListener('palimind:assistant-reply', onReply);
      window.removeEventListener('palimind:message-sent', onSent);
    };
  }, []);

  // Knowledge has its own two modes. A deep link or restored view may land
  // there while chatMode is still "llm", so normalise it once per visit.
  useEffect(() => {
    if (activeView === 'knowledge' && chatMode === 'llm') setChatMode('ask');
  }, [activeView, chatMode, setChatMode]);

  // App-level commands: navigation, view toggles and global modals.
  useCommandHandlers({
    'general.palette': () => setCommandPaletteOpen(true),
    'general.shortcuts': () => setShortcutsModalOpen(true),
    'general.settings': () => {
      window.dispatchEvent(new CustomEvent('palimind:open-settings'));
    },
    'view.toggle-sidebar': toggleSidebar,
    'view.toggle-theme': () => setTheme(theme === 'dark' ? 'light' : 'dark'),
    'view.toggle-artifacts': () => {
      setArtifactPanelOpen(!artifactPanelOpen);
    },
    'view.toggle-workbench': () => {
      toggleWorkbench();
    },
    'view.browse-artifacts': () => setActiveView('artifacts'),
    'nav.chat': () => {
      setActiveView('chat');
      setChatMode('llm');
    },
    'nav.knowledge': () => {
      setActiveView('knowledge');
      setChatMode('ask');
    },
    'nav.agents': () => setActiveView('agents'),
    'nav.projects': () => setActiveView('projects'),
    'nav.artifacts': () => setActiveView('artifacts'),
    'nav.graph': () => {
      window.dispatchEvent(new CustomEvent('palimind:open-graph'));
    },
    'nav.search': () => setCommandPaletteOpen(true),
    'chat.toggle-mode': () =>
      setChatMode(
        activeView === 'knowledge' ? (chatMode === 'do' ? 'ask' : 'do') : 'llm',
      ),
    'agents.new': () => {
      window.dispatchEvent(new CustomEvent('palimind:new-agent'));
    },
    'agents.orchestrate': () => {
      window.dispatchEvent(new CustomEvent('palimind:open-agent-graph'));
    },
    'agents.skills': () => {
      window.dispatchEvent(new CustomEvent('palimind:open-skill-manager'));
    },
    'agents.plans': () => {
      window.dispatchEvent(new CustomEvent('palimind:open-plan-review'));
    },
    'agents.tasks': () => {
      window.dispatchEvent(new CustomEvent('palimind:open-task-monitor'));
    },
    'agents.kanban': () => {
      setActiveView('agents');
      setAgentsView('hq');
      setAgentsWorkTab('tasks');
    },
    'chat.quick-ask': () => {
      window.dispatchEvent(new Event('palimind:quick-ask'));
    },
    'chat.compare-models': () => setCompareOpen(true),
  });

  // The Agents area reuses the global chat surface but is backed by the
  // selected agent's own scope (separate sessions, model and settings). A
  // project context wins for chat/knowledge so project sessions, config and
  // knowledge stay isolated. One resolver keeps every surface consistent.
  const scope = resolveScope(activeView, {
    agentId: selectedAgentId,
    projectId: activeProjectId,
  });

  useEffect(() => {
    // A late config response from a scope we already left must not overwrite
    // the model/MoE settings of the scope now on screen.
    let cancelled = false;
    async function init() {
      try {
        const fieldsData = await api.fields.list();
        if (cancelled) return;
        setActiveField(fieldsData.active_field);
        setIsIndexing(fieldsData.is_indexing);
        if (fieldsData.is_indexing) {
          setIndexingStatus(fieldsData.indexing_status || 'Indexing knowledge base...');
        }
        if (!scope) return;
        const configData = await api.config.get(scope);
        if (cancelled) return;
        if (configData.chat_model) {
          setCurrentModel(configData.chat_model);
        }
        if (configData.moe_sub_mode) {
          setLlmSubMode(configData.moe_sub_mode as 'default' | 'moe' | 'deep_research');
        }
        if (configData.moe_orchestrator_model) {
          setOrchestratorModel(configData.moe_orchestrator_model);
        }
        if (configData.moe_worker_model) {
          setWorkerModel(configData.moe_worker_model);
        }
      } catch (e) {
        if (cancelled) return;
        console.error('Init error:', e);
        window.dispatchEvent(
          new CustomEvent('palimind:connection', {
            detail: {
              ok: false,
              message:
                'The local engine is not responding. Start PaliMind, then retry.',
            },
          }),
        );
      }
    }
    init();
    return () => {
      cancelled = true;
    };
  }, [
    scope, setActiveField, setIsIndexing, setIndexingStatus, setCurrentModel,
    setLlmSubMode, setOrchestratorModel, setWorkerModel,
  ]);

  useEffect(() => {
    if (!scope || (scope === 'field' && !activeField)) {
      setSessions([]);
      setActiveSessionId(null);
      return;
    }
    // Clear the previous scope first, and ignore a late response from a scope
    // we have already left, so histories never cross between scopes.
    let cancelled = false;
    setSessions([]);
    setActiveSessionId(null);
    api.sessions.list(scope).then(data => {
      if (cancelled || data.error) return;
      setSessions(data.sessions);
      setActiveSessionId(data.active_session_id);
    }).catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [scope, activeField, setSessions, setActiveSessionId]);

  const [compareOpen, setCompareOpen] = useState(false);
  const containerClass = [
    isRecording ? 'recording' : '',
    isTranscribing ? 'transcribing' : '',
    isSpeaking ? 'speaking' : '',
  ].filter(Boolean).join(' ');

  return (
    <ChatStreamProvider>
      <AppLayout
        className={containerClass}
        sidebar={
          <ResponsiveSidebar>
            <Sidebar />
          </ResponsiveSidebar>
        }
        sidePanel={<SidePanel />}
      >
        <SetupProgress />
        <ConnectionBanner />
        <div className="view-enter" key={activeView}>
          <Suspense fallback={null}>
            {activeView === 'chat' && <ChatArea />}
            {activeView === 'agents' &&
              (AGENTS_V2_ENABLED ? <AgentsShellV2 /> : <AgentsWorkspace />)}
            {activeView === 'knowledge' && <KnowledgeView />}
            {activeView === 'projects' && <ProjectsView />}
            {activeView === 'artifacts' && <ArtifactsView />}
          </Suspense>
        </div>
        <Suspense fallback={null}>
          <AgentManager />
          <CompareModal open={compareOpen} onClose={() => setCompareOpen(false)} />
          <SettingsPage />
          <DirectoryPicker />
          <KnowledgeGraph />
          <ShortcutsModal />
          <CommandPalette />
          <QuickAsk />
          <AgentGraph />
          <SkillManager />
          <PlanReview />
          <ResearchPlanModal />
          <TaskMonitor />
        </Suspense>
        <ToastContainer />
      </AppLayout>
    </ChatStreamProvider>
  );
}
