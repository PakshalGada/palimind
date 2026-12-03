import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Archive,
  BookOpen,
  Download,
  FolderPlus,
  Globe,
  MoreHorizontal,
  Network,
  Plus,
  RefreshCw,
  Search,
  Settings,
} from 'lucide-react';
import ChatArea from '../../components/ChatArea';
import SurfaceHeader from '../../components/layout/SurfaceHeader';
import { useApp } from '../../AppContext';
import { api } from '../../api';
import { EmptyState, Popover, SkeletonList } from '../../ui/primitives';
import { AppIcon } from '../../ui/AppIcon';
import type { KnowledgeSpace, Project } from '../../types';
import {
  knowledgeScopeForProject,
  knowledgeScopeForSpace,
  knowledgeTabKeyFor,
  type KnowledgeSurfaceScope,
} from '../../lib/knowledgeScope';
import CreateSpaceDialog from './CreateSpaceDialog';
import CrossSpaceSearchDialog from './CrossSpaceSearchDialog';
import SourcesPanel from './SourcesPanel';
import FilesPanel from './FilesPanel';
import InsightsPanel from './InsightsPanel';
import SpaceSettingsDialog from './SpaceSettingsDialog';
import { useDocumentIndex } from './useDocumentIndex';
import '../view.css';
import './KnowledgeView.css';

type Tab = 'ask' | 'files' | 'sources' | 'insights';

const TABS: { id: Tab; label: string; icon: typeof BookOpen }[] = [
  { id: 'ask', label: 'Ask', icon: BookOpen },
  { id: 'files', label: 'Files', icon: Archive },
  { id: 'sources', label: 'Sources', icon: Globe },
  { id: 'insights', label: 'Insights', icon: Network },
];

function leaf(path: string): string {
  const parts = path.split(/[\\/]+/).filter(Boolean);
  return parts[parts.length - 1] || path;
}

function readStoredTab(scopeKey: string, isProject: boolean): Tab {
  if (typeof window === 'undefined') return 'ask';
  try {
    const stored = localStorage.getItem(knowledgeTabKeyFor(scopeKey)) as Tab | null;
    const allowed: Tab[] = isProject ? ['ask', 'files', 'insights'] : ['ask', 'files', 'sources', 'insights'];
    return stored && allowed.includes(stored) ? stored : 'ask';
  } catch {
    return 'ask';
  }
}

export default function KnowledgeView() {
  const {
    activeField,
    activeProjectId,
    isIndexing,
    addToast,
    setActiveProjectId,
  } = useApp();
  const [spaces, setSpaces] = useState<KnowledgeSpace[]>([]);
  const [activeSpaceId, setActiveSpaceId] = useState<string | null>(null);
  const [spacesLoading, setSpacesLoading] = useState(true);
  const [spacesError, setSpacesError] = useState<string | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [projectLoading, setProjectLoading] = useState(false);
  const [tab, setTab] = useState<Tab>('ask');
  const [createOpen, setCreateOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [createMode, setCreateMode] = useState<'create' | 'link'>('create');
  const [sourceCount, setSourceCount] = useState(0);
  const [pendingSourceId, setPendingSourceId] = useState<string | null>(null);
  const [pendingFilePath, setPendingFilePath] = useState<string | null>(null);
  const [pendingAdd, setPendingAdd] = useState(false);

  const activeSpace = useMemo(() => {
    return (
      spaces.find((space) => space.id === activeSpaceId) ||
      spaces.find((space) => space.root === activeField) ||
      null
    );
  }, [spaces, activeSpaceId, activeField]);

  const scope = useMemo<KnowledgeSurfaceScope | null>(() => {
    if (activeProjectId) return knowledgeScopeForProject(project);
    return knowledgeScopeForSpace(activeSpace);
  }, [activeProjectId, project, activeSpace]);

  const index = useDocumentIndex(scope);
  const scopeKey = scope?.scope ?? '';

  const fetchSpaces = useCallback(async () => {
    setSpacesLoading(true);
    setSpacesError(null);
    try {
      const data = await api.spaces.list();
      setSpaces(data.spaces || []);
      setActiveSpaceId(data.active_space_id || null);
    } catch (e) {
      setSpacesError(e instanceof Error ? e.message : 'Could not load knowledge spaces.');
    } finally {
      setSpacesLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchSpaces();
    const handler = () => void fetchSpaces();
    window.addEventListener('palimind:spaces-changed', handler);
    window.addEventListener('palimind:field-added', handler);
    return () => {
      window.removeEventListener('palimind:spaces-changed', handler);
      window.removeEventListener('palimind:field-added', handler);
    };
  }, [fetchSpaces]);

  useEffect(() => {
    if (!activeProjectId) {
      setProject(null);
      return;
    }
    let cancelled = false;
    setProjectLoading(true);
    void (async () => {
      try {
        const data = await api.projects.get(activeProjectId);
        if (!cancelled && !data.error && data.id) setProject(data);
      } catch {
        if (!cancelled) setProject(null);
      } finally {
        if (!cancelled) setProjectLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeProjectId]);

  // Keep the Sources badge honest without requiring the tab to mount.
  const fetchSourceCount = useCallback(async () => {
    if (!activeSpace) {
      setSourceCount(0);
      return;
    }
    try {
      const data = await api.spaces.sources.list(activeSpace.id, { limit: 1 });
      if (!data.error) setSourceCount(data.total || 0);
    } catch {
      setSourceCount(0);
    }
  }, [activeSpace]);

  useEffect(() => {
    void fetchSourceCount();
    const handler = () => void fetchSourceCount();
    window.addEventListener('palimind:sources-changed', handler);
    return () => window.removeEventListener('palimind:sources-changed', handler);
  }, [fetchSourceCount]);

  // Restore the last tab per scope, and never leave a hidden tab selected when
  // switching from a space into a project.
  useEffect(() => {
    setTab(readStoredTab(scopeKey, Boolean(activeProjectId)));
    setPendingSourceId(null);
    setPendingFilePath(null);
  }, [scopeKey, activeProjectId]);

  useEffect(() => {
    if (!scopeKey) return;
    try {
      localStorage.setItem(knowledgeTabKeyFor(scopeKey), tab);
    } catch {
      // storage unavailable
    }
  }, [scopeKey, tab]);

  useEffect(() => {
    const tabHandler = (event: Event) => {
      const detail = (event as CustomEvent<{ tab?: Tab }>).detail;
      if (!detail?.tab) return;
      if (detail.tab === 'sources' && activeProjectId) return;
      setTab(detail.tab);
    };
    const addHandler = () => {
      if (activeProjectId) return;
      setPendingAdd(true);
      setTab('sources');
    };
    window.addEventListener('palimind:open-knowledge-tab', tabHandler);
    window.addEventListener('palimind:add-source', addHandler);
    return () => {
      window.removeEventListener('palimind:open-knowledge-tab', tabHandler);
      window.removeEventListener('palimind:add-source', addHandler);
    };
  }, [activeProjectId]);

  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<{
        sourceId?: string;
        path?: string;
        spaceId?: string;
        scope?: string;
      }>).detail;
      if (!detail) return;
      if (detail.spaceId && activeSpace && detail.spaceId !== activeSpace.id) {
        const target = spaces.find((space) => space.id === detail.spaceId);
        if (target) {
          if (activeProjectId) setActiveProjectId(null);
          void api.spaces.activate(target.id).then(() => {
            setActiveSpaceId(target.id);
            window.dispatchEvent(new CustomEvent('palimind:spaces-changed'));
          });
        }
      }
      if (detail.sourceId) {
        setPendingSourceId(detail.sourceId);
        setTab('sources');
      } else if (detail.path) {
        setPendingFilePath(detail.path);
        setTab('files');
      }
    };
    window.addEventListener('palimind:open-source', handler);
    window.addEventListener('palimind:open-knowledge-source', handler);
    return () => {
      window.removeEventListener('palimind:open-source', handler);
      window.removeEventListener('palimind:open-knowledge-source', handler);
    };
  }, [activeSpace, spaces, activeProjectId, setActiveProjectId]);

  const activate = async (space: KnowledgeSpace) => {
    try {
      if (activeProjectId) setActiveProjectId(null);
      const data = await api.spaces.activate(space.id);
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      setActiveSpaceId(space.id);
      window.dispatchEvent(new CustomEvent('palimind:spaces-changed'));
      window.dispatchEvent(new CustomEvent('palimind:field-added'));
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not open the space.', { tone: 'error' });
    }
  };

  const openCreate = (mode: 'create' | 'link') => {
    setCreateMode(mode);
    setCreateOpen(true);
  };

  const sync = async () => {
    const result = await index.sync();
    if (result.error || !result.run) {
      addToast(result.error || 'Could not start a sync.', { tone: 'error' });
      return;
    }
    addToast('Sync started', { tone: 'success' });
  };

  const renameSpace = async () => {
    if (!activeSpace) return;
    const name = window.prompt('Rename knowledge space', activeSpace.name);
    if (!name || name.trim() === activeSpace.name) return;
    try {
      const data = await api.spaces.update(activeSpace.id, { name: name.trim() });
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      addToast('Space renamed', { tone: 'success' });
      await fetchSpaces();
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not rename the space.', { tone: 'error' });
    }
  };

  const healthLabel = index.stats?.stale
    ? 'Rebuild needed'
    : index.stats?.failed
      ? `${index.stats.failed} failed`
      : index.stats
        ? 'Ready'
        : null;

  const meta = scope ? (
    <>
      {index.loading && !index.stats ? (
        'Reading index…'
      ) : (
        <>
          {index.stats ? `${index.stats.files} files` : '—'}
          {scope.isProject ? '' : ` · ${sourceCount} sources`}
          {index.stats?.last_indexed ? ` · synced ${relativeLabel(index.stats.last_indexed)}` : ''}
        </>
      )}
      {healthLabel ? (
        <span className={`knowledge-pill knowledge-pill--${index.stats?.stale || index.stats?.failed ? 'warn' : 'ok'}`}>
          {healthLabel}
        </span>
      ) : null}
      {scope.root ? <span className="knowledge-scope-path">{leaf(scope.root)}</span> : null}
    </>
  ) : null;

  return (
    <div className="view-frame">
      <SurfaceHeader
        title={scope?.name || (activeField ? leaf(activeField) : 'Knowledge')}
        meta={meta}
        actions={
          scope ? (
            <>
              {!scope.isProject && spaces.length > 1 ? (
                <select
                  className="ui-select knowledge-space-switch"
                  aria-label="Switch knowledge space"
                  value={activeSpace?.id ?? ''}
                  onChange={(e) => {
                    const target = spaces.find((space) => space.id === e.target.value);
                    if (target) void activate(target);
                  }}
                >
                  {spaces.map((space) => (
                    <option key={space.id} value={space.id}>
                      {space.name}
                    </option>
                  ))}
                </select>
              ) : null}
              {scope.isProject ? (
                <button
                  type="button"
                  className="ui-btn ui-btn--sm"
                  onClick={() => setActiveProjectId(null)}
                  title="Leave the project and use a knowledge space"
                >
                  Spaces
                </button>
              ) : (
                <button
                  type="button"
                  className="ui-btn ui-btn--sm"
                  onClick={() => {
                    setPendingSourceId(null);
                    setPendingAdd(true);
                    setTab('sources');
                  }}
                >
                  <Globe size={13} /> Add source
                </button>
              )}
              <button type="button" className="ui-btn ui-btn--sm" onClick={() => setSearchOpen(true)}>
                <Search size={13} /> Search
              </button>
              <Popover
                ariaLabel="More knowledge actions"
                align="end"
                trigger={
                  <button
                    type="button"
                    className="ui-btn ui-btn--sm knowledge-more-btn"
                    aria-label="More knowledge actions"
                  >
                    <MoreHorizontal size={15} />
                  </button>
                }
              >
                {(close) => (
                  <div className="knowledge-menu">
                    {!scope.isProject ? (
                      <>
                        <button
                          type="button"
                          className="knowledge-menu__item"
                          onClick={() => {
                            close();
                            openCreate('create');
                          }}
                        >
                          <Plus size={14} /> New space
                        </button>
                        <button
                          type="button"
                          className="knowledge-menu__item"
                          onClick={() => {
                            close();
                            void renameSpace();
                          }}
                        >
                          <Settings size={14} /> Rename space
                        </button>
                        <button
                          type="button"
                          className="knowledge-menu__item"
                          onClick={() => {
                            close();
                            setSettingsOpen(true);
                          }}
                        >
                          <Settings size={14} /> Space settings
                        </button>
                      </>
                    ) : null}
                    <button
                      type="button"
                      className="knowledge-menu__item"
                      onClick={() => {
                        close();
                        window.dispatchEvent(
                          new CustomEvent('palimind:open-graph', {
                            detail: { scope: scope.scope },
                          }),
                        );
                      }}
                    >
                      <Network size={14} /> Graph
                    </button>
                    {!scope.isProject && activeSpace ? (
                      <>
                        <a
                          className="knowledge-menu__item"
                          href={`/api/spaces/${encodeURIComponent(activeSpace.id)}/export`}
                          download
                          onClick={close}
                        >
                          <Download size={14} /> Export vault
                        </a>
                        <a
                          className="knowledge-menu__item"
                          href={api.spaces.backupUrl(activeSpace.id)}
                          download
                          onClick={close}
                        >
                          <Archive size={14} /> Download backup
                        </a>
                      </>
                    ) : null}
                  </div>
                )}
              </Popover>
              <button
                type="button"
                className="ui-btn ui-btn--primary ui-btn--sm"
                onClick={() => void sync()}
                disabled={index.syncing || isIndexing}
              >
                <RefreshCw size={13} className={index.syncing ? 'is-spinning' : undefined} />{' '}
                {index.syncing ? 'Syncing…' : 'Sync'}
              </button>
            </>
          ) : undefined
        }
      />

      {scope ? (
        <>
          <div className="knowledge-tabs" role="tablist" aria-label="Knowledge workspace">
            {TABS.filter((item) => !(scope.isProject && item.id === 'sources')).map((item) => {
              const Icon = item.icon;
              const count =
                item.id === 'files'
                  ? index.stats?.files
                  : item.id === 'sources'
                    ? sourceCount
                    : undefined;
              return (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={tab === item.id}
                  className={`knowledge-tab${tab === item.id ? ' is-active' : ''}`}
                  onClick={() => setTab(item.id)}
                >
                  <Icon size={14} /> {item.label}
                  {count != null ? <span className="knowledge-tab__count">{count}</span> : null}
                </button>
              );
            })}
          </div>

          {tab === 'ask' ? (
            <div className="view-frame__chat">
              <ChatArea />
            </div>
          ) : tab === 'files' ? (
            <FilesPanel
              scope={scope}
              index={index}
              openPath={pendingFilePath}
              onOpenSource={(id) => {
                setPendingSourceId(id);
                setTab('sources');
              }}
            />
          ) : tab === 'sources' && !scope.isProject ? (
            <SourcesPanel
              spaceId={scope.spaceId}
              onCountChange={setSourceCount}
              openSourceId={pendingSourceId}
              onOpenSourceConsumed={() => setPendingSourceId(null)}
              openAdd={pendingAdd}
              onAddConsumed={() => setPendingAdd(false)}
            />
          ) : (
            <InsightsPanel
              scope={scope}
              index={index}
              sourceCount={sourceCount}
              onOpenSource={(id) => {
                if (scope.isProject) return;
                setPendingSourceId(id);
                setTab('sources');
              }}
            />
          )}
        </>
      ) : spacesLoading || projectLoading ? (
        <div className="view-frame__body">
          <SkeletonList rows={5} avatar={false} />
        </div>
      ) : spacesError ? (
        <div className="view-frame__body">
          <EmptyState
            glyph={<AppIcon name="book" size={32} />}
            title="Couldn't load knowledge"
            description={spacesError}
            action={
              <button type="button" className="ui-btn" onClick={() => void fetchSpaces()}>
                Retry
              </button>
            }
          />
        </div>
      ) : (
        <div className="view-frame__body">
          <EmptyState
            glyph={<AppIcon name="book" size={32} />}
            title={spaces.length ? 'Choose a knowledge space' : 'Create your first knowledge space'}
            description={
              spaces.length
                ? 'Pick a space from the sidebar, or create another one to keep a separate folder, sources and graph.'
                : 'Create a space or connect a folder, then ask questions with citations.'
            }
            action={
              <div className="knowledge-empty-actions">
                <button
                  type="button"
                  className="ui-btn ui-btn--primary"
                  onClick={() => openCreate('create')}
                >
                  <FolderPlus size={14} /> Create a space
                </button>
                <button type="button" className="ui-btn" onClick={() => openCreate('link')}>
                  Connect a folder
                </button>
              </div>
            }
          />
          {spaces.length ? (
            <div className="knowledge-space-list">
              {spaces.map((space) => (
                <button
                  key={space.id}
                  type="button"
                  className="knowledge-space-card"
                  onClick={() => void activate(space)}
                >
                  <strong>{space.name}</strong>
                  <span>{space.root}</span>
                </button>
              ))}
            </div>
          ) : null}
        </div>
      )}

      <CreateSpaceDialog
        open={createOpen}
        initialMode={createMode}
        onClose={() => setCreateOpen(false)}
        onCreated={(space) => {
          setActiveSpaceId(space.id);
          setTab('files');
          void fetchSpaces();
        }}
      />
      <CrossSpaceSearchDialog open={searchOpen} onClose={() => setSearchOpen(false)} />
      {activeSpace && !activeProjectId ? (
        <SpaceSettingsDialog
          open={settingsOpen}
          spaceId={activeSpace.id}
          onClose={() => setSettingsOpen(false)}
          onChanged={() => {
            void fetchSourceCount();
            void index.refresh();
          }}
        />
      ) : null}
    </div>
  );
}

function relativeLabel(value: number): string {
  const ms = value < 1e12 ? value * 1000 : value;
  const diff = Date.now() - ms;
  if (diff < 45_000) return 'just now';
  const minutes = Math.round(diff / 60_000);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(ms).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}
