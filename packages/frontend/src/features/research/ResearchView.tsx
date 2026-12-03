import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUpRight,
  BookOpen,
  Copy,
  Download,
  FileText,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import { useConfirm } from '../../app/ConfirmDialog';
import MessageContent from '../../app/chat/MessageContent';
import SurfaceHeader from '../../app/layout/SurfaceHeader';
import { EmptyState, InlineError, SkeletonList } from '../../ui/primitives';
import type {
  CitationPayload,
  ResearchProject,
  ResearchProjectSummary,
  ResearchReport,
  ResearchTimelineEntry,
} from '../../types';
import { formatMarkdown } from '../../utils/markdown';
import { exactTime, relativeTime } from '../../utils/time';
import './research.css';

const OPEN_PROJECT_KEY = 'palimind:research-open-project';

type Tab = 'report' | 'findings' | 'sources' | 'timeline';

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
}

function downloadText(filename: string, text: string) {
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export default function ResearchView({
  embedded = false,
  onClose,
}: {
  /** Render without the page header, for the chat-scoped research dialog. */
  embedded?: boolean;
  /** Called after arming Deep Research so the hosting dialog can close. */
  onClose?: () => void;
} = {}) {
  const { addToast, setChatMode, setLlmSubMode } = useApp();
  const confirm = useConfirm();

  const [projects, setProjects] = useState<ResearchProjectSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [project, setProject] = useState<ResearchProject | null>(null);
  const [projectLoading, setProjectLoading] = useState(false);
  const [tab, setTab] = useState<Tab>('report');
  const [query, setQuery] = useState('');
  const [reportId, setReportId] = useState<string | null>(null);
  const selectSeq = useRef(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.research.projects();
      setProjects(data.projects ?? []);
    } catch {
      setError('Could not load research. Check that the local engine is running.');
    } finally {
      setLoading(false);
    }
  }, []);

  const select = useCallback(
    async (id: string) => {
      const seq = ++selectSeq.current;
      setSelectedId(id);
      setProjectLoading(true);
      setProject(null);
      setTab('report');
      try {
        const data = await api.research.project(id);
        if (seq !== selectSeq.current) return;
        if (data.error || !data.id) {
          setSelectedId(null);
          addToast(data.error || 'Research project not found.', { tone: 'error' });
          return;
        }
        setProject(data);
        setReportId(data.reports?.[0]?.id ?? null);
      } catch {
        if (seq === selectSeq.current) {
          setSelectedId(null);
          addToast('Could not open research project.', { tone: 'error' });
        }
      } finally {
        if (seq === selectSeq.current) setProjectLoading(false);
      }
    },
    [addToast],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // A finished deep-research run leaves its project id here so "Open" from the
  // completion toast lands on the report instead of an empty workspace.
  const didInit = useRef(false);
  useEffect(() => {
    if (didInit.current || loading) return;
    didInit.current = true;
    let pending = '';
    try {
      pending = sessionStorage.getItem(OPEN_PROJECT_KEY) || '';
      if (pending) sessionStorage.removeItem(OPEN_PROJECT_KEY);
    } catch {
      pending = '';
    }
    const target = pending || projects[0]?.id;
    if (target) void select(target);
  }, [loading, projects, select]);

  useEffect(() => {
    const open = (event: Event) => {
      const detail = (event as CustomEvent<{ project_id?: string }>).detail;
      if (detail?.project_id) {
        void load();
        void select(detail.project_id);
      }
    };
    window.addEventListener('palimind:research-project', open);
    return () => window.removeEventListener('palimind:research-project', open);
  }, [load, select]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return projects;
    return projects.filter(
      (item) =>
        item.title.toLowerCase().includes(needle) ||
        item.query.toLowerCase().includes(needle),
    );
  }, [projects, query]);

  const reports = project?.reports ?? [];
  const activeReport: ResearchReport | null =
    reports.find((item) => item.id === reportId) ?? reports[0] ?? null;

  // The report text already carries [n] markers from the citation pass; the
  // saved source list is in the same order, so rebuild a payload for popovers.
  const reportCitations = useMemo<CitationPayload | undefined>(() => {
    if (!activeReport || !project?.sources?.length) return undefined;
    return {
      text: activeReport.report,
      citations: [],
      sources: project.sources,
      bibliography: '',
      accuracy: 0,
      coverage: 0,
      mean_score: 0,
      cited_markers: [],
    };
  }, [activeReport, project?.sources]);

  const startNew = () => {
    setChatMode('llm');
    setLlmSubMode('deep_research');
    onClose?.();
    addToast('Deep Research is armed — describe what to investigate.', {
      title: 'New research',
      tone: 'success',
    });
  };

  const remove = async (target: ResearchProjectSummary) => {
    const ok = await confirm(`Delete “${target.title}” and its saved sources?`, {
      title: 'Delete research project',
      confirmLabel: 'Delete',
      danger: true,
    });
    if (!ok) return;
    try {
      await api.research.remove(target.id);
      if (selectedId === target.id) {
        selectSeq.current += 1;
        setProject(null);
        setSelectedId(null);
      }
      await load();
      addToast('Research project deleted', { tone: 'success' });
    } catch {
      addToast('Could not delete the research project.', { tone: 'error' });
    }
  };

  const copyReport = async () => {
    if (!activeReport) return;
    try {
      await navigator.clipboard.writeText(activeReport.report);
      addToast('Report copied', { tone: 'success' });
    } catch {
      addToast('Could not copy the report.', { tone: 'error' });
    }
  };

  const downloadReport = () => {
    if (!activeReport) return;
    const slug = (project?.title || 'research')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 60);
    downloadText(`${slug || 'research'}.md`, activeReport.report);
  };

  const headerActions = (
    <>
      <button
        type="button"
        className="ui-btn ui-btn--ghost ui-btn--sm"
        onClick={() => void load()}
        disabled={loading}
      >
        <RefreshCw size={14} /> Refresh
      </button>
      <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" onClick={startNew}>
        <Plus size={15} /> New research
      </button>
    </>
  );

  return (
    <div className={`research-view${embedded ? ' research-view--embedded' : ''}`}>
      {!embedded && (
        <SurfaceHeader
          title="Research"
          meta={
            loading
              ? 'Loading…'
              : error
                ? 'Unavailable'
                : `${projects.length} ${projects.length === 1 ? 'project' : 'projects'}`
          }
          actions={headerActions}
        />
      )}

      <div className="research-body">
        <aside className="research-list" aria-label="Research projects">
          {embedded && (
            <div className="research-list__actions">
              <button
                type="button"
                className="ui-btn ui-btn--primary ui-btn--sm"
                onClick={startNew}
              >
                <Plus size={14} /> New
              </button>
              <button
                type="button"
                className="ui-btn ui-btn--ghost ui-btn--sm"
                onClick={() => void load()}
                disabled={loading}
                aria-label="Refresh research"
                title="Refresh research"
              >
                <RefreshCw size={14} />
              </button>
            </div>
          )}
          <label className="research-search">
            <Search size={14} />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search research"
              aria-label="Search research projects"
            />
          </label>

          {loading && <SkeletonList rows={4} />}
          {!loading && error && <InlineError title="Research unavailable" message={error} />}
          {!loading && !error && filtered.length === 0 && (
            <p className="research-list__empty">
              {query
                ? 'No research matches that search.'
                : 'No research yet. Run Deep Research from chat and it will appear here.'}
            </p>
          )}

          {!loading && !error && filtered.length > 0 && (
            <ul className="research-list__items">
              {filtered.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className={`research-row${selectedId === item.id ? ' is-active' : ''}`}
                    onClick={() => void select(item.id)}
                  >
                    <span className="research-row__title">{item.title}</span>
                    <span className="research-row__meta">
                      {relativeTime(item.updated_at)}
                      {item.report_count > 0 && ` · ${item.report_count} report${item.report_count === 1 ? '' : 's'}`}
                    </span>
                    <span className="research-row__counts">
                      {item.source_count} sources · {item.finding_count} findings
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <section className="research-detail">
          {!selectedId && !projectLoading && (
            <EmptyState
              icon={<Sparkles size={22} />}
              title="No research selected"
              description="Deep Research saves every report, finding and source here. Start a run from chat or pick a project on the left."
              action={
                <button type="button" className="ui-btn ui-btn--primary ui-btn--sm" onClick={startNew}>
                  <Plus size={15} /> Start deep research
                </button>
              }
            />
          )}

          {projectLoading && (
            <div className="research-detail__loading">
              <SkeletonList rows={6} />
            </div>
          )}

          {project && !projectLoading && (
            <>
              <header className="research-hero">
                <div className="research-hero__text">
                  <h2>{project.title}</h2>
                  {project.query && project.query !== project.title && (
                    <p className="research-hero__query">{project.query}</p>
                  )}
                  <p className="research-hero__meta" title={exactTime(project.created_at)}>
                    {project.reports.length} report{project.reports.length === 1 ? '' : 's'} ·{' '}
                    {project.sources.length} sources · {project.findings.length} findings ·{' '}
                    {relativeTime(project.updated_at)}
                  </p>
                </div>
                <div className="research-hero__actions">
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--sm"
                    onClick={() => void copyReport()}
                    disabled={!activeReport}
                    title="Copy the report as Markdown"
                  >
                    <Copy size={14} /> Copy
                  </button>
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--sm"
                    onClick={downloadReport}
                    disabled={!activeReport}
                    title="Download the report as Markdown"
                  >
                    <Download size={14} /> Download
                  </button>
                  <button
                    type="button"
                    className="ui-btn ui-btn--ghost ui-btn--sm research-hero__danger"
                    onClick={() => void remove(project)}
                    title="Delete this research project"
                  >
                    <Trash2 size={14} /> Delete
                  </button>
                </div>
              </header>

              <div className="research-tabs" role="tablist" aria-label="Research sections">
                {(
                  [
                    ['report', 'Report', project.reports.length],
                    ['findings', 'Findings', project.findings.length],
                    ['sources', 'Sources', project.sources.length],
                    ['timeline', 'Timeline', project.timeline.length],
                  ] as const
                ).map(([id, label, count]) => (
                  <button
                    key={id}
                    type="button"
                    role="tab"
                    aria-selected={tab === id}
                    className={`research-tab${tab === id ? ' is-active' : ''}`}
                    onClick={() => setTab(id)}
                  >
                    {label}
                    <span className="research-tab__count">{count}</span>
                  </button>
                ))}
              </div>

              <div className="research-panel">
                {tab === 'report' && (
                  <>
                    {reports.length > 1 && (
                      <label className="research-report-picker">
                        <span>Report</span>
                        <select
                          value={activeReport?.id ?? ''}
                          onChange={(event) => setReportId(event.target.value)}
                        >
                          {reports.map((item, index) => (
                            <option key={item.id} value={item.id}>
                              {index === 0 ? 'Latest' : `Report ${reports.length - index}`} —{' '}
                              {relativeTime(item.created_at)}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {activeReport ? (
                      <article className="research-report">
                        <MessageContent
                          content={activeReport.report}
                          citations={reportCitations}
                        />
                      </article>
                    ) : (
                      <EmptyState
                        compact
                        icon={<FileText size={18} />}
                        title="No report yet"
                        description="The research run did not produce a report."
                      />
                    )}
                  </>
                )}

                {tab === 'findings' &&
                  (project.findings.length === 0 ? (
                    <EmptyState
                      compact
                      icon={<BookOpen size={18} />}
                      title="No findings recorded"
                      description="Findings appear when research agents complete their sub-topics."
                    />
                  ) : (
                    <div className="research-findings">
                      {project.findings.map((finding) => (
                        <details key={finding.id} className="research-finding">
                          <summary>
                            <span className="research-finding__title">{finding.title}</span>
                            <span className="research-finding__meta">
                              {relativeTime(finding.created_at)}
                            </span>
                          </summary>
                          {finding.research_question && (
                            <p className="research-finding__question">
                              {finding.research_question}
                            </p>
                          )}
                          <div
                            className="research-finding__body"
                            dangerouslySetInnerHTML={{
                              __html: formatMarkdown(finding.content),
                            }}
                          />
                        </details>
                      ))}
                    </div>
                  ))}

                {tab === 'sources' &&
                  (project.sources.length === 0 ? (
                    <EmptyState
                      compact
                      icon={<BookOpen size={18} />}
                      title="No sources"
                      description="Sources are collected while the research agents read the web."
                    />
                  ) : (
                    <ol className="research-sources">
                      {project.sources.map((source, index) => {
                        const location = source.url || source.file || '';
                        return (
                          <li key={`${location}-${index}`} className="research-source">
                            <span className="research-source__marker">{index + 1}</span>
                            <div className="research-source__text">
                              <span className="research-source__title">
                                {source.title || location || 'Source'}
                              </span>
                              <span className="research-source__meta">
                                {source.kind === 'document'
                                  ? source.file
                                  : hostOf(source.url || '')}
                                {typeof source.score === 'number' && source.score > 0
                                  ? ` · quality ${Math.round(source.score * 100)}%`
                                  : ''}
                              </span>
                              {source.snippet && (
                                <span className="research-source__snippet">{source.snippet}</span>
                              )}
                            </div>
                            {source.url && (
                              <a
                                className="research-source__open"
                                href={source.url}
                                target="_blank"
                                rel="noreferrer"
                                title="Open source"
                              >
                                <ArrowUpRight size={14} />
                              </a>
                            )}
                          </li>
                        );
                      })}
                    </ol>
                  ))}

                {tab === 'timeline' &&
                  (project.timeline.length === 0 ? (
                    <EmptyState
                      compact
                      icon={<Sparkles size={18} />}
                      title="No activity"
                      description="Plan, sources, findings and the report are recorded here."
                    />
                  ) : (
                    <ol className="research-timeline">
                      {[...project.timeline].reverse().map((entry: ResearchTimelineEntry, index) => (
                        <li key={`${entry.at}-${index}`} className="research-timeline__item">
                          <span className={`research-timeline__dot is-${entry.type}`} />
                          <span className="research-timeline__text">{entry.text}</span>
                          <span className="research-timeline__time" title={exactTime(entry.at)}>
                            {relativeTime(entry.at)}
                          </span>
                        </li>
                      ))}
                    </ol>
                  ))}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
