import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Check,
  ChevronLeft,
  ChevronRight,
  FileText,
  FolderOpen,
  Info,
  RefreshCw,
  Search,
  Settings2,
  Trash2,
} from 'lucide-react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import { useDebouncedValue } from '../../hooks/useDebouncedValue';
import { Dialog, EmptyState, ProgressBar, SkeletonList } from '../../ui/primitives';
import { relativeTime } from '../../utils/time';
import type {
  DocumentFile,
  DocumentFileDetail,
  DocumentIndexRun,
} from '../../types';
import type { KnowledgeSurfaceScope } from '../../lib/knowledgeScope';
import type { useDocumentIndex } from './useDocumentIndex';
import RetrievalSettingsDialog from './RetrievalSettingsDialog';

interface Props {
  scope: KnowledgeSurfaceScope;
  index: ReturnType<typeof useDocumentIndex>;
  openPath?: string | null;
  onOpenSource?: (sourceId: string) => void;
}

const PAGE_SIZE = 40;

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="knowledge-metric">
      <span className="knowledge-metric__icon">
        <FileText size={14} />
      </span>
      <span className="knowledge-metric__body">
        <span className="knowledge-metric__value">{value}</span>
        <span className="knowledge-metric__label">{label}</span>
        {hint ? <span className="knowledge-metric__hint">{hint}</span> : null}
      </span>
    </div>
  );
}

function runIsActive(run: DocumentIndexRun | null): boolean {
  return Boolean(run && ['queued', 'running', 'starting', 'paused'].includes(String(run.status)));
}

function runProgress(run: DocumentIndexRun): number | null {
  const total = Number(run.total || 0);
  if (!total) return null;
  return Math.max(0, Math.min(1, Number(run.processed || 0) / total));
}

export default function FilesPanel({ scope, index, openPath, onOpenSource }: Props) {
  const { addToast } = useApp();
  const [query, setQuery] = useState('');
  const debouncedQuery = useDebouncedValue(query.trim(), 250);
  const [docType, setDocType] = useState('');
  const [docYear, setDocYear] = useState('');
  const [status, setStatus] = useState('all');
  const [sort, setSort] = useState('recent');
  const [offset, setOffset] = useState(0);
  const [files, setFiles] = useState<DocumentFile[]>([]);
  const [total, setTotal] = useState(0);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [detail, setDetail] = useState<DocumentFileDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [runs, setRuns] = useState<DocumentIndexRun[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const fileSeq = useRef(0);
  const detailSeq = useRef(0);

  const { stats, diagnostics, run, syncing, error, refresh, sync, cancel, resume } = index;
  const years = useMemo(() => stats?.years ?? [], [stats]);
  const types = useMemo(() => stats?.types ?? [], [stats]);
  const activeRun = runIsActive(run);

  useEffect(() => {
    setOffset(0);
  }, [debouncedQuery, docType, docYear, status, sort, scope.scope, scope.spaceId, scope.root]);

  useEffect(() => {
    setSelectedPath(null);
    setDetail(null);
    setFiles([]);
    setTotal(0);
    setOffset(0);
    setQuery('');
    setDocType('');
    setDocYear('');
    setStatus('all');
  }, [scope.spaceId, scope.root]);

  const loadFiles = useCallback(async () => {
    const seq = ++fileSeq.current;
    setListLoading(true);
    setListError(null);
    try {
      const data = await api.document.files({
        scope: scope.scope,
        q: debouncedQuery,
        doc_type: docType,
        doc_year: docYear ? Number(docYear) : undefined,
        status,
        sort,
        limit: PAGE_SIZE,
        offset,
      });
      if (seq !== fileSeq.current) return;
      if (data.error) {
        setListError(data.error);
        return;
      }
      setFiles(data.files || []);
      setTotal(data.total || 0);
    } catch (e) {
      if (seq === fileSeq.current) {
        setListError(e instanceof Error ? e.message : 'Could not load files.');
      }
    } finally {
      if (seq === fileSeq.current) setListLoading(false);
    }
  }, [scope.scope, scope.spaceId, scope.root, debouncedQuery, docType, docYear, status, sort, offset]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  useEffect(() => {
    if (!openPath) return;
    setSelectedPath(openPath);
    setQuery('');
    setDocType('');
    setDocYear('');
    setStatus('all');
    setOffset(0);
  }, [openPath]);

  useEffect(() => {
    if (!files.length) return;
    if (openPath && selectedPath === openPath) return;
    if (!selectedPath || (!openPath && !files.some((file) => file.path === selectedPath))) {
      setSelectedPath(files[0].path);
    }
  }, [files, selectedPath, openPath]);

  useEffect(() => {
    if (!selectedPath) {
      setDetail(null);
      return;
    }
    const seq = ++detailSeq.current;
    setDetailLoading(true);
    setDetailError(null);
    void (async () => {
      try {
        const data = await api.document.fileDetail(selectedPath, scope.scope);
        if (seq !== detailSeq.current) return;
        if (data.error) {
          setDetailError(data.error);
          setDetail(null);
          return;
        }
        setDetail(data);
      } catch (e) {
        if (seq === detailSeq.current) {
          setDetailError(e instanceof Error ? e.message : 'Could not open the file.');
        }
      } finally {
        if (seq === detailSeq.current) setDetailLoading(false);
      }
    })();
  }, [selectedPath, scope.scope, scope.spaceId, scope.root]);

  const loadRuns = useCallback(async () => {
    setRunsLoading(true);
    try {
      const data = await api.document.runs(scope.scope, 30);
      setRuns(data.runs || []);
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not load sync history.', { tone: 'error' });
    } finally {
      setRunsLoading(false);
    }
  }, [scope.scope, addToast]);

  useEffect(() => {
    if (historyOpen) void loadRuns();
  }, [historyOpen, loadRuns]);

  const reindexSelected = async () => {
    if (!selectedPath) return;
    try {
      const data = await api.document.reindexFile(selectedPath, scope.scope);
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      addToast('File reindexed', { tone: 'success' });
      void refresh();
      void loadFiles();
      const detailData = await api.document.fileDetail(selectedPath, scope.scope);
      if (!detailData.error) setDetail(detailData);
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not reindex the file.', { tone: 'error' });
    }
  };

  const removeSelected = async () => {
    if (!selectedPath) return;
    const name = selectedPath.split(/[\\/]/).pop() || selectedPath;
    if (!window.confirm(`Remove "${name}" from the index? The file stays on disk.`)) return;
    try {
      const data = await api.document.removeFile(selectedPath, scope.scope);
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      addToast('File removed from the index', { tone: 'success' });
      setSelectedPath(null);
      setDetail(null);
      void refresh();
      void loadFiles();
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not remove the file.', { tone: 'error' });
    }
  };

  const copyPath = (path: string) => {
    void navigator.clipboard
      .writeText(path)
      .then(() => addToast('Path copied', { tone: 'success' }))
      .catch(() => addToast('Could not copy the path.', { tone: 'error' }));
  };

  const issues = (diagnostics?.issues ?? []).filter((item) => item.severity !== 'info');
  const failedFiles = Number(stats?.failed || run?.failed || 0);
  const rangeStart = total ? offset + 1 : 0;
  const rangeEnd = Math.min(offset + PAGE_SIZE, total);

  return (
    <div className="knowledge-files">
      <div className="knowledge-files__overview">
        {stats ? (
          <div className="knowledge-metrics">
            <Metric label="Files" value={String(stats.files)} hint={stats.index_ready ? 'Indexed' : 'No index'} />
            <Metric label="Chunks" value={String(stats.chunks)} hint={`${stats.summaries} summaries`} />
            <Metric
              label="Last sync"
              value={relativeTime(stats.last_indexed)}
              hint={`${(stats.index_size / (1024 * 1024)).toFixed(1)} MB index`}
            />
            <Metric
              label="Health"
              value={failedFiles ? `${failedFiles} failed` : stats.stale ? 'Reindex' : 'Ready'}
              hint={stats.stale_reason || (activeRun ? 'Sync running' : 'All checks passed')}
            />
          </div>
        ) : null}

        {error ? (
          <div className="knowledge-notice knowledge-notice--error">
            <AlertTriangle size={15} />
            <span>
              <strong>Could not read this index</strong>
              <p>{error}</p>
            </span>
            <button type="button" className="ui-btn ui-btn--sm" onClick={() => void refresh()}>
              Retry
            </button>
          </div>
        ) : null}

        {stats?.stale ? (
          <div className="knowledge-notice">
            <Info size={15} />
            <span>
              <strong>Index needs a rebuild</strong>
              <p>{stats.stale_reason || 'The embedding model or chunker changed since this index was built.'}</p>
            </span>
            <button type="button" className="ui-btn ui-btn--sm" disabled={syncing} onClick={() => void sync()}>
              <RefreshCw size={13} /> Sync
            </button>
          </div>
        ) : null}

        {issues.length ? (
          <div className="knowledge-notice">
            <AlertTriangle size={15} />
            <span>
              <strong>{issues.length} index check(s) need attention</strong>
              <ul className="knowledge-issues">
                {issues.slice(0, 3).map((item) => (
                  <li key={item.code} className={`knowledge-issue knowledge-issue--${item.severity}`}>
                    {item.message}
                  </li>
                ))}
              </ul>
            </span>
            <button type="button" className="ui-btn ui-btn--sm" onClick={() => setDiagnosticsOpen(true)}>
              Details
            </button>
          </div>
        ) : null}

        {activeRun ? (
          <div className="knowledge-run knowledge-run--live">
            <div className="knowledge-run__head">
              <span className="knowledge-run__title">
                <Activity size={13} /> {run?.phase || 'Indexing'}
              </span>
              <span className="knowledge-run__summary">
                <span>
                  {run?.processed ?? 0}/{run?.total ?? 0} files
                </span>
                <span>{run?.status}</span>
              </span>
            </div>
            <div className="knowledge-run__progress">
              <div className="knowledge-run__bar">
                <span
                  className={`knowledge-run__fill${runProgress(run!) == null ? ' is-indeterminate' : ''}`}
                  style={runProgress(run!) != null ? { width: `${(runProgress(run!) || 0) * 100}%` } : undefined}
                />
              </div>
              <span className="knowledge-run__phase">{run?.message || 'Working…'}</span>
            </div>
            <div className="knowledge-run__actions">
              {run?.status === 'running' || run?.status === 'queued' ? (
                <button type="button" className="ui-btn ui-btn--sm" onClick={() => void cancel()}>
                  Cancel
                </button>
              ) : run?.status === 'paused' ? (
                <button type="button" className="ui-btn ui-btn--sm" onClick={() => void resume()}>
                  Resume
                </button>
              ) : null}
              <button type="button" className="ui-btn ui-btn--sm" onClick={() => setHistoryOpen(true)}>
                Activity
              </button>
            </div>
          </div>
        ) : null}
      </div>

      <div className="knowledge-library">
        <div className="knowledge-library__list">
          <div className="knowledge-library__tools">
            <div className="knowledge-search">
              <Search size={14} />
              <input
                value={query}
                placeholder="Search indexed files…"
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            <select className="ui-select" value={docType} onChange={(e) => setDocType(e.target.value)}>
              <option value="">All types</option>
              {types.map((item) => (
                <option key={item.type} value={item.type}>
                  {item.type} ({item.files})
                </option>
              ))}
            </select>
            <select className="ui-select" value={docYear} onChange={(e) => setDocYear(e.target.value)}>
              <option value="">All years</option>
              {years.map((item) => (
                <option key={item.year} value={item.year}>
                  {item.year} ({item.files})
                </option>
              ))}
            </select>
            <select className="ui-select" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="all">All statuses</option>
              <option value="ready">Indexed</option>
              <option value="failed">Failed</option>
              <option value="summary">Has summary</option>
              <option value="no-summary">No summary</option>
            </select>
            <select className="ui-select" value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="recent">Recent</option>
              <option value="path">Path</option>
              <option value="type">Type</option>
              <option value="chunks">Chunks</option>
              <option value="year">Year</option>
            </select>
            <button type="button" className="ui-btn ui-btn--sm" onClick={() => setHistoryOpen(true)}>
              <Activity size={13} /> Activity
            </button>
            <button type="button" className="ui-btn ui-btn--sm" onClick={() => setSettingsOpen(true)}>
              <Settings2 size={13} /> Settings
            </button>
          </div>

          <div className="knowledge-library__count">
            {total ? `${rangeStart}–${rangeEnd} of ${total} file${total === 1 ? '' : 's'}` : 'No indexed files'}
            {activeRun ? ' · indexing' : ''}
          </div>

          {listLoading && !files.length ? (
            <SkeletonList rows={8} avatar={false} />
          ) : listError ? (
            <EmptyState
              compact
              title="Couldn't load files"
              description={listError}
              action={
                <button type="button" className="ui-btn ui-btn--sm" onClick={() => void loadFiles()}>
                  Retry
                </button>
              }
            />
          ) : files.length === 0 ? (
            <div className="knowledge-library__empty">
              <EmptyState
                compact
                glyph={<FolderOpen size={22} />}
                title={total === 0 && !query && !docType && !docYear && status === 'all' ? 'Nothing indexed yet' : 'No files match'}
                description={
                  total === 0 && !query && !docType && !docYear && status === 'all'
                    ? 'Add files to this folder and run Sync. Supported: PDF, DOCX, PPTX, XLSX, Markdown, text, code, CSV, images and video.'
                    : 'Try a broader search or clear a filter.'
                }
                action={
                  total === 0 ? (
                    <button type="button" className="ui-btn ui-btn--primary" disabled={syncing} onClick={() => void sync()}>
                      <RefreshCw size={13} /> {syncing ? 'Syncing…' : 'Sync folder'}
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="ui-btn ui-btn--sm"
                      onClick={() => {
                        setQuery('');
                        setDocType('');
                        setDocYear('');
                        setStatus('all');
                      }}
                    >
                      Clear filters
                    </button>
                  )
                }
              />
            </div>
          ) : (
            <ul className="knowledge-files">
              {files.map((file) => (
                <li key={file.path}>
                  <button
                    type="button"
                    className={`knowledge-file${selectedPath === file.path ? ' is-active' : ''}`}
                    onClick={() => setSelectedPath(file.path)}
                  >
                    <span className="knowledge-file__icon">
                      <FileText size={14} />
                    </span>
                    <span className="knowledge-file__body">
                      <span className="knowledge-file__name">{file.name}</span>
                      <span className="knowledge-file__path">{file.path}</span>
                      <span className="knowledge-file__meta">
                        <span>{file.doc_type || 'other'}</span>
                        {file.doc_year ? <span>{file.doc_year}</span> : null}
                        <span>{file.chunks} chunks</span>
                        {file.pages ? <span>{file.pages} pages</span> : null}
                        <span>{relativeTime(file.last_indexed)}</span>
                      </span>
                    </span>
                    {file.failed ? (
                      <span className="knowledge-pill knowledge-pill--error">
                        <AlertTriangle size={10} /> Failed
                      </span>
                    ) : file.has_summary ? (
                      <span className="knowledge-pill knowledge-pill--ok">
                        <Check size={10} /> Summary
                      </span>
                    ) : (
                      <span className="knowledge-pill">Indexed</span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}

          {total > PAGE_SIZE ? (
            <div className="knowledge-pager">
              <button
                type="button"
                className="ui-btn ui-btn--sm"
                disabled={offset === 0 || listLoading}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              >
                <ChevronLeft size={13} /> Previous
              </button>
              <button
                type="button"
                className="ui-btn ui-btn--sm"
                disabled={offset + PAGE_SIZE >= total || listLoading}
                onClick={() => setOffset(offset + PAGE_SIZE)}
              >
                Next <ChevronRight size={13} />
              </button>
            </div>
          ) : null}
        </div>

        <div className="knowledge-library__detail">
          {detailLoading ? (
            <SkeletonList rows={8} avatar={false} />
          ) : detailError ? (
            <EmptyState compact title="Couldn't open file" description={detailError} />
          ) : detail ? (
            <div className="knowledge-detail">
              <div className="knowledge-detail__head">
                <div>
                  <h3>{detail.name}</h3>
                  <p title={detail.path}>{detail.path}</p>
                </div>
                <span className={`knowledge-pill knowledge-pill--${detail.exists_on_disk ? 'ok' : 'error'}`}>
                  {detail.exists_on_disk ? 'On disk' : 'Missing'}
                </span>
              </div>

              <div className="knowledge-detail__meta">
                <span>{detail.doc_type || 'other'}</span>
                {detail.doc_year ? <span>{detail.doc_year}</span> : null}
                <span>{detail.chunks} chunks</span>
                {detail.total_pages ? <span>{detail.total_pages} pages</span> : null}
                <span>indexed {relativeTime(detail.last_indexed)}</span>
                {detail.source_site ? <span>{detail.source_site}</span> : null}
              </div>

              <div className="knowledge-detail__actions">
                <button type="button" className="ui-btn ui-btn--sm" onClick={() => void reindexSelected()}>
                  <RefreshCw size={13} /> Reindex
                </button>
                {detail.source_id && onOpenSource ? (
                  <button
                    type="button"
                    className="ui-btn ui-btn--sm"
                    onClick={() => onOpenSource(detail.source_id)}
                  >
                    <FileText size={13} /> Open saved source
                  </button>
                ) : null}
                {detail.source_url ? (
                  <a className="ui-btn ui-btn--sm" href={detail.source_url} target="_blank" rel="noreferrer">
                    Original
                  </a>
                ) : null}
                <button type="button" className="ui-btn ui-btn--sm" onClick={() => copyPath(detail.path)}>
                  Copy path
                </button>
                <button type="button" className="ui-btn ui-btn--sm" onClick={() => void removeSelected()}>
                  <Trash2 size={13} /> Remove from index
                </button>
              </div>

              {detail.summary ? (
                <div className="knowledge-detail__section">
                  <h4>Summary</h4>
                  <p className="knowledge-summary">{detail.summary}</p>
                </div>
              ) : (
                <div className="knowledge-detail__section">
                  <h4>Summary</h4>
                  <p className="knowledge-muted">No summary yet. Sync again or enable summaries in retrieval settings.</p>
                </div>
              )}

              {detail.sections?.length ? (
                <div className="knowledge-detail__section">
                  <h4>Sections</h4>
                  <ul className="knowledge-outline">
                    {detail.sections.slice(0, 12).map((section, i) => (
                      <li key={`${section.main_section}-${section.title}-${i}`}>
                        <span className="knowledge-outline__title">
                          {section.title || section.main_section || 'Untitled section'}
                        </span>
                        <span className="knowledge-outline__meta">
                          {section.chunks} chunk{section.chunks === 1 ? '' : 's'}
                          {section.page_start ? ` · p. ${section.page_start}` : ''}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {detail.entities?.length ? (
                <div className="knowledge-detail__section">
                  <h4>Entities</h4>
                  <div className="knowledge-tags">
                    {detail.entities.slice(0, 18).map((entity) => (
                      <span key={`${entity.text}-${entity.type}`} className="knowledge-tag" title={entity.type}>
                        {entity.text}
                        {entity.mentions > 1 ? ` · ${entity.mentions}` : ''}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}

              {detail.previews?.length ? (
                <div className="knowledge-detail__section">
                  <h4>Passages</h4>
                  <div className="knowledge-passages">
                    {detail.previews.slice(0, 6).map((preview) => (
                      <div key={`${preview.id}-${preview.index}`} className="knowledge-passage">
                        <div className="knowledge-passage__head">
                          <span className="knowledge-pill">{preview.section || 'Passage'}</span>
                          {preview.page ? <span className="knowledge-muted">p. {preview.page}</span> : null}
                          {preview.tokens ? <span className="knowledge-muted">{preview.tokens} tokens</span> : null}
                        </div>
                        <p>{preview.content}</p>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : (
            <div className="knowledge-detail-empty">
              <FileText size={22} />
              <h3>Select a file</h3>
              <p>See its summary, sections, entities and indexed passages.</p>
            </div>
          )}
        </div>
      </div>

      <Dialog
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        title="Sync activity"
        subtitle="Recent index runs for this scope."
        width={720}
      >
        <div className="knowledge-runs">
          {run && runIsActive(run) ? (
            <div className="knowledge-run">
              <div className="knowledge-run__head">
                <span className="knowledge-run__title">
                  <Activity size={13} /> Current run
                </span>
                <span className="knowledge-run__summary">{run.status}</span>
              </div>
              <div className="knowledge-run__progress">
                <ProgressBar value={runProgress(run)} label={`${run.processed}/${run.total} files`} />
                <span className="knowledge-run__phase">{run.message || run.phase}</span>
              </div>
            </div>
          ) : null}
          {runsLoading ? (
            <SkeletonList rows={4} avatar={false} />
          ) : runs.length === 0 ? (
            <EmptyState compact title="No sync history" description="Run a sync to see progress and errors here." />
          ) : (
            <ul className="knowledge-runs">
              {runs.map((item) => (
                <li key={item.run_id} className="knowledge-run">
                  <div className="knowledge-run__head">
                    <span className="knowledge-run__title">
                      <Activity size={13} /> {relativeTime(item.created_at)}
                      <span className="knowledge-run__message">{item.message || item.phase}</span>
                    </span>
                    <span className="knowledge-run__summary">
                      <span>{item.status}</span>
                      <span>{item.indexed} indexed</span>
                      {item.failed ? <span>{item.failed} failed</span> : null}
                    </span>
                  </div>
                  {Array.isArray(item.errors) && item.errors.length ? (
                    <div className="knowledge-run__detail">
                      <ul className="knowledge-errors">
                        {item.errors.slice(0, 8).map((err, i) => (
                          <li key={`${item.run_id}-${i}`}>
                            <AlertTriangle size={11} />
                            <span>
                              {err.path ? `${err.path}: ` : ''}
                              {err.error}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </div>
      </Dialog>

      <Dialog
        open={diagnosticsOpen}
        onClose={() => setDiagnosticsOpen(false)}
        title="Index diagnostics"
        subtitle="Integrity checks for this scope. These are signals, not automatic fixes."
        width={680}
      >
        <div className="space-settings">
          <section className="space-settings__section">
            <h4>Checks</h4>
            {diagnostics?.issues?.length ? (
              <ul className="knowledge-issues">
                {diagnostics.issues.map((item) => (
                  <li key={item.code} className={`knowledge-issue knowledge-issue--${item.severity}`}>
                    <strong>{item.code}</strong> — {item.message}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="knowledge-muted">No diagnostics issues reported.</p>
            )}
          </section>
          <section className="space-settings__section">
            <h4>Index</h4>
            <dl className="knowledge-facts knowledge-facts--inline">
              <div>
                <dt>Files</dt>
                <dd>{diagnostics?.files ?? stats?.files ?? 0}</dd>
              </div>
              <div>
                <dt>Chunks</dt>
                <dd>{diagnostics?.chunks ?? stats?.chunks ?? 0}</dd>
              </div>
              <div>
                <dt>Summaries</dt>
                <dd>{diagnostics?.summaries ?? stats?.summaries ?? 0}</dd>
              </div>
              <div>
                <dt>Embedding model</dt>
                <dd>{stats?.index_model || '—'}</dd>
              </div>
              <div>
                <dt>Dimension</dt>
                <dd>{stats?.index_dim ?? '—'}</dd>
              </div>
              <div>
                <dt>Last sync</dt>
                <dd>{relativeTime(stats?.last_indexed)}</dd>
              </div>
            </dl>
            {diagnostics?.missing_files?.length ? (
              <>
                <p className="knowledge-warn">
                  {diagnostics.missing_files.length} indexed file(s) no longer exist on disk.
                </p>
                <ul className="knowledge-issues">
                  {diagnostics.missing_files.slice(0, 20).map((path) => (
                    <li key={path} className="knowledge-issue">
                      {path}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </section>
        </div>
      </Dialog>

      <RetrievalSettingsDialog
        open={settingsOpen}
        scope={scope.scope}
        onClose={() => setSettingsOpen(false)}
        onSaved={() => void refresh()}
      />
    </div>
  );
}
