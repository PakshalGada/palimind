import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  CalendarDays,
  Database,
  FileText,
  Link2,
  Network,
  RefreshCw,
  Sparkles,
} from 'lucide-react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import { EmptyState, SkeletonList } from '../../ui/primitives';
import { relativeTime } from '../../utils/time';
import type { KnowledgeSource } from '../../types';
import type { KnowledgeSurfaceScope } from '../../lib/knowledgeScope';
import type { useDocumentIndex } from './useDocumentIndex';

interface Props {
  scope: KnowledgeSurfaceScope;
  index: ReturnType<typeof useDocumentIndex>;
  sourceCount: number;
  onOpenSource?: (sourceId: string) => void;
}

interface SignalSide {
  title: string;
  file_path: string;
  url: string;
  quote: string;
}

interface Signals {
  aliases: { canonical: string; labels: string[]; mentions: number }[];
  contradictions: { entity: string; reason: string; a: SignalSide; b: SignalSide }[];
  agreements: { entity: string; a: SignalSide; b: SignalSide }[];
}

interface DigestPreview {
  title: string;
  text: string;
  source_count: number;
  changed_count: number;
  attention_count: number;
}

interface Usage {
  total_bytes: number;
  quota_bytes: number;
  percent: number | null;
  exceeded: boolean;
}

function formatBytes(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '0 MB';
  if (value >= 1024 * 1024 * 1024) return `${(value / (1024 * 1024 * 1024)).toFixed(1)} GB`;
  if (value >= 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.round(value / 1024)} KB`;
}

function SignalCard({
  kind,
  entity,
  reason,
  a,
  b,
  onOpen,
}: {
  kind: 'contradiction' | 'agreement';
  entity: string;
  reason?: string;
  a: SignalSide;
  b: SignalSide;
  onOpen?: (path: string, sourceId: string) => void;
}) {
  return (
    <article className={`knowledge-signal knowledge-signal--${kind}`}>
      <header className="knowledge-signal__head">
        <span className="knowledge-pill">{kind === 'contradiction' ? 'Check' : 'Agreement'}</span>
        <strong>{entity}</strong>
        {reason ? <span className="knowledge-muted">{reason}</span> : null}
      </header>
      <div className="knowledge-signal__sides">
        {[a, b].map((side, index) => (
          <div key={`${side.file_path}-${index}`} className="knowledge-signal__side">
            <div className="knowledge-signal__source">
              <FileText size={11} />
              <span title={side.file_path}>{side.title || side.file_path.split('/').pop()}</span>
              {side.url ? (
                <a href={side.url} target="_blank" rel="noreferrer" className="knowledge-link">
                  <ArrowUpRight size={11} /> Original
                </a>
              ) : null}
              {onOpen ? (
                <button
                  type="button"
                  className="knowledge-link"
                  onClick={() => onOpen(side.file_path, '')}
                >
                  Open
                </button>
              ) : null}
            </div>
            <blockquote>{side.quote}</blockquote>
          </div>
        ))}
      </div>
    </article>
  );
}

export default function InsightsPanel({ scope, index, sourceCount, onOpenSource }: Props) {
  const { addToast } = useApp();
  const [signals, setSignals] = useState<Signals | null>(null);
  const [signalsLoading, setSignalsLoading] = useState(false);
  const [digest, setDigest] = useState<DigestPreview | null>(null);
  const [digestBusy, setDigestBusy] = useState(false);
  const [digests, setDigests] = useState<KnowledgeSource[]>([]);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [graph, setGraph] = useState<{
    nodes: number;
    edges: number;
    typed?: Record<string, number>;
  } | null>(null);

  const spaceId = scope.spaceId;
  const { stats, refresh } = index;

  const loadSignals = useCallback(async () => {
    if (!spaceId) {
      setSignals(null);
      return;
    }
    setSignalsLoading(true);
    try {
      const data = await api.spaces.signals(spaceId);
      if (!data.error) {
        setSignals({
          aliases: data.aliases || [],
          contradictions: data.contradictions || [],
          agreements: data.agreements || [],
        });
      }
    } catch {
      setSignals(null);
    } finally {
      setSignalsLoading(false);
    }
  }, [spaceId]);

  const loadDigest = useCallback(async () => {
    if (!spaceId) {
      setDigest(null);
      setDigests([]);
      return;
    }
    try {
      const [preview, history] = await Promise.all([
        api.spaces.digest.preview(spaceId, 7),
        api.spaces.digest.list(spaceId),
      ]);
      if (!preview.error) setDigest(preview);
      if (!history.error) setDigests(history.digests || []);
    } catch {
      // Digests are optional.
    }
  }, [spaceId]);

  const loadUsage = useCallback(async () => {
    if (!spaceId) {
      setUsage(null);
      return;
    }
    try {
      const data = await api.spaces.usage(spaceId);
      if (!data.error) setUsage(data);
    } catch {
      setUsage(null);
    }
  }, [spaceId]);

  const loadGraph = useCallback(async () => {
    try {
      const data = await api.graph.get({ scope: scope.scope });
      if (!data.error) {
        setGraph({
          nodes: data.nodes?.length ?? 0,
          edges: data.edges?.length ?? 0,
          typed: data.typed_relations,
        });
      }
    } catch {
      setGraph(null);
    }
  }, [scope.scope, scope.spaceId, scope.root]);

  useEffect(() => {
    setSignals(null);
    setDigest(null);
    setDigests([]);
    setUsage(null);
    setGraph(null);
    void loadSignals();
    void loadDigest();
    void loadUsage();
    void loadGraph();
  }, [loadSignals, loadDigest, loadUsage, loadGraph]);

  const generateDigest = async () => {
    if (!spaceId) return;
    setDigestBusy(true);
    try {
      const data = await api.spaces.digest.create(spaceId, 7, true);
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      addToast('Digest saved as a source', { tone: 'success' });
      await loadDigest();
      window.dispatchEvent(new CustomEvent('palimind:sources-changed'));
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not build the digest.', { tone: 'error' });
    } finally {
      setDigestBusy(false);
    }
  };

  const refreshAll = () => {
    void refresh();
    void loadSignals();
    void loadDigest();
    void loadUsage();
    void loadGraph();
  };

  const openSignalSource = (path: string, sourceId: string) => {
    if (sourceId && onOpenSource) {
      onOpenSource(sourceId);
      return;
    }
    // Signals expose a file path; the Files tab can open it by path.
    window.dispatchEvent(
      new CustomEvent('palimind:open-knowledge-source', {
        detail: { path, scope: scope.scope },
      }),
    );
  };

  const contradictionCount = signals?.contradictions.length ?? 0;
  const agreementCount = signals?.agreements.length ?? 0;
  const aliasCount = signals?.aliases.length ?? 0;

  return (
    <div className="knowledge-scroll knowledge-insights">
      <div className="knowledge-card__head">
        <h3>
          <Sparkles size={15} /> Insights
        </h3>
        <button type="button" className="knowledge-link" onClick={refreshAll}>
          <RefreshCw size={11} /> Refresh
        </button>
      </div>

      <div className="knowledge-columns knowledge-insights__top">
        <section className="knowledge-card">
          <div className="knowledge-card__head">
            <h3>
              <CalendarDays size={14} /> Daily digest
            </h3>
            {spaceId ? (
              <button
                type="button"
                className="knowledge-link"
                disabled={digestBusy}
                onClick={() => void generateDigest()}
              >
                {digestBusy ? 'Building…' : 'Generate now'}
              </button>
            ) : null}
          </div>
          {!spaceId ? (
            <p className="knowledge-muted">Digests are available for knowledge spaces, not projects.</p>
          ) : digests.length || digest ? (
            <>
              <div className="knowledge-facts knowledge-facts--inline">
                <div>
                  <dt>New sources</dt>
                  <dd>{digest?.source_count ?? 0}</dd>
                </div>
                <div>
                  <dt>Changed</dt>
                  <dd>{digest?.changed_count ?? 0}</dd>
                </div>
                <div>
                  <dt>Needs attention</dt>
                  <dd>{digest?.attention_count ?? 0}</dd>
                </div>
              </div>
              {digest ? (
                <pre className="knowledge-digest-preview">{digest.text.slice(0, 1800)}</pre>
              ) : null}
              {digests.length ? (
                <div className="knowledge-digest-history">
                  {digests.slice(0, 4).map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className="knowledge-link"
                      onClick={() => onOpenSource?.(item.id)}
                    >
                      {item.title || 'Digest'} · {relativeTime(item.fetched_at)}
                    </button>
                  ))}
                </div>
              ) : null}
            </>
          ) : (
            <EmptyState
              compact
              title="No digest yet"
              description="Build a digest of recent saves, changes and open questions."
              action={
                <button type="button" className="ui-btn ui-btn--sm" onClick={() => void generateDigest()}>
                  Build digest
                </button>
              }
            />
          )}
        </section>

        <section className="knowledge-card">
          <div className="knowledge-card__head">
            <h3>
              <Network size={14} /> Knowledge graph
            </h3>
            {scope.isProject ? (
              <span className="knowledge-muted">Project scope</span>
            ) : (
              <button
                type="button"
                className="knowledge-link"
                onClick={() =>
                  window.dispatchEvent(
                    new CustomEvent('palimind:open-graph', { detail: { scope: scope.scope } }),
                  )
                }
              >
                Open graph <ArrowUpRight size={11} />
              </button>
            )}
          </div>
          <div className="knowledge-facts knowledge-facts--inline">
            <div>
              <dt>Nodes</dt>
              <dd>{graph?.nodes ?? 0}</dd>
            </div>
            <div>
              <dt>Edges</dt>
              <dd>{graph?.edges ?? 0}</dd>
            </div>
            <div>
              <dt>Aliases</dt>
              <dd>{aliasCount}</dd>
            </div>
          </div>
          {graph?.typed ? (
            <p className="knowledge-muted">
              {Object.entries(graph.typed)
                .slice(0, 6)
                .map(([relation, count]) => `${relation}: ${count}`)
                .join(' · ')}
            </p>
          ) : (
            <p className="knowledge-muted">Build the graph from indexed sources to explore entities and relations.</p>
          )}
          <div className="knowledge-detail__actions">
            {!scope.isProject ? (
              <button
                type="button"
                className="ui-btn ui-btn--sm"
                onClick={() =>
                  void api.graph.rebuild().then(() => {
                    addToast('Rebuilding the knowledge graph…', { tone: 'success' });
                  })
                }
              >
                Rebuild
              </button>
            ) : null}
            {spaceId ? (
              <>
                <a
                  className="ui-btn ui-btn--sm"
                  href={`/api/spaces/${encodeURIComponent(spaceId)}/graph/export?format=json`}
                  download
                >
                  JSON
                </a>
                <a
                  className="ui-btn ui-btn--sm"
                  href={`/api/spaces/${encodeURIComponent(spaceId)}/graph/export?format=graphml`}
                  download
                >
                  GraphML
                </a>
              </>
            ) : null}
          </div>
        </section>
      </div>

      <div className="knowledge-columns">
        <section className="knowledge-card">
          <div className="knowledge-card__head">
            <h3>
              <Link2 size={14} /> Signals
            </h3>
            <span className="knowledge-muted">
              {contradictionCount} to check · {agreementCount} agreeing
            </span>
          </div>
          {!spaceId ? (
            <p className="knowledge-muted">Signals are computed per knowledge space.</p>
          ) : signalsLoading ? (
            <SkeletonList rows={4} avatar={false} />
          ) : contradictionCount + agreementCount + aliasCount === 0 ? (
            <p className="knowledge-muted">No aliases, agreements or contradictions found yet.</p>
          ) : (
            <div className="knowledge-signals">
              {signals?.contradictions.slice(0, 3).map((item, i) => (
                <SignalCard
                  key={`c-${item.entity}-${i}`}
                  kind="contradiction"
                  entity={item.entity}
                  reason={item.reason}
                  a={item.a}
                  b={item.b}
                  onOpen={openSignalSource}
                />
              ))}
              {signals?.agreements.slice(0, 2).map((item, i) => (
                <SignalCard
                  key={`a-${item.entity}-${i}`}
                  kind="agreement"
                  entity={item.entity}
                  a={item.a}
                  b={item.b}
                  onOpen={openSignalSource}
                />
              ))}
              {aliasCount ? (
                <div className="knowledge-tags">
                  {signals?.aliases.slice(0, 12).map((alias) => (
                    <span key={alias.canonical} className="knowledge-tag" title={`${alias.mentions} mentions`}>
                      {alias.labels.join(' / ')}
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
          )}
        </section>

        <section className="knowledge-card">
          <div className="knowledge-card__head">
            <h3>
              <Database size={14} /> Storage
            </h3>
            <span className="knowledge-muted">
              {stats?.files ?? 0} files · {sourceCount} saved sources
            </span>
          </div>
          {usage ? (
            <>
              <div className="knowledge-facts">
                <div>
                  <dt>Used</dt>
                  <dd>{formatBytes(usage.total_bytes)}</dd>
                </div>
                <div>
                  <dt>Quota</dt>
                  <dd>{usage.quota_bytes ? formatBytes(usage.quota_bytes) : 'Unlimited'}</dd>
                </div>
              </div>
              {usage.quota_bytes ? (
                <div className="knowledge-run__bar">
                  <span
                    className="knowledge-run__fill"
                    style={{ width: `${Math.min(100, usage.percent ?? 0)}%` }}
                  />
                </div>
              ) : null}
              {usage.exceeded ? (
                <p className="knowledge-warn">
                  <AlertTriangle size={12} /> Storage quota exceeded. Delete a source or raise the quota in
                  space settings.
                </p>
              ) : null}
            </>
          ) : (
            <p className="knowledge-muted">Storage usage is available for saved sources in a space.</p>
          )}
          <div className="knowledge-facts knowledge-facts--inline">
            <div>
              <dt>Summaries</dt>
              <dd>{stats?.summaries ?? 0}</dd>
            </div>
            <div>
              <dt>Failed</dt>
              <dd>{stats?.failed ?? 0}</dd>
            </div>
            <div>
              <dt>Last sync</dt>
              <dd>{relativeTime(stats?.last_indexed)}</dd>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
