import CollapsibleMessage from '../components/CollapsibleMessage';
import { SourcesPanel } from '@/components/sources/SourcesPanel';
import type { AskMeta, AskTimings, StreamState, VideoTarget } from './types';

/**
 * The answer half of the live turn. Sources sit under the answer; the activity
 * panel above owns process, approvals and tool detail.
 */
function formatTokens(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '0';
  return value >= 1000 ? `${(value / 1000).toFixed(1)}k` : String(Math.round(value));
}

function formatCost(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return 'local · $0';
  return `≈$${value < 0.01 ? value.toFixed(4) : value.toFixed(2)}`;
}

function prefill(text: string): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent('palimind:prefill-composer', { detail: { text } }));
}

/** Token/cost, escalation and follow-up UI shared by the live answer footer. */
export function LiveRunFooter({
  usage,
  escalation,
  suggestions,
  settled,
  onSuggestion = prefill,
}: {
  usage: StreamState['usage'];
  escalation: string | null;
  suggestions: string[];
  settled: boolean;
  onSuggestion?: (text: string) => void;
}) {
  return (
    <>
      {(usage || escalation) && (
        <div className="live-run-meta">
          {escalation && <span className="live-run-meta__chip">{escalation}</span>}
          {usage && (
            <span className="live-run-meta__chip act-tabular">
              {formatTokens(usage.prompt_tokens)} in ·{' '}
              {formatTokens(usage.completion_tokens)} out ·{' '}
              {formatCost(Number(usage.estimated_cost_usd ?? 0))}
            </span>
          )}
        </div>
      )}
      {settled && suggestions.length > 0 && (
        <div className="live-followups" aria-label="Suggested follow-ups">
          {suggestions.map((suggestion) => (
            <button
              key={suggestion}
              type="button"
              className="live-followups__chip"
              onClick={() => onSuggestion(suggestion)}
            >
              {suggestion}
            </button>
          ))}
        </div>
      )}
    </>
  );
}

function AskGroundingFooter({
  meta,
  timings,
  settled,
}: {
  meta: AskMeta;
  timings: AskTimings | null;
  settled: boolean;
}) {
  if (!settled) return null;
  const depth = meta.instant ? 'Instant' : meta.early_exit ? 'Fast · keyword' : 'Fast';
  const ms = timings?.total_ms ? `${Math.round(timings.total_ms)} ms` : null;
  if (!meta.grounded && !meta.consulted) {
    return (
      <div className="ask-grounding ask-grounding--empty">
        <span>No indexed source matched this question.</span>
        <button
          type="button"
          className="knowledge-link"
          onClick={() => window.dispatchEvent(new CustomEvent('palimind:open-knowledge-tab', { detail: { tab: 'files' } }))}
        >
          Open Files
        </button>
        <button
          type="button"
          className="knowledge-link"
          onClick={() => window.dispatchEvent(new CustomEvent('palimind:add-source'))}
        >
          Add a source
        </button>
      </div>
    );
  }
  return (
    <div className="ask-grounding">
      <span className="ask-grounding__summary">
        Grounded in {meta.passages || meta.sources.length || 1} passage
        {(meta.passages || meta.sources.length || 1) === 1 ? '' : 's'}
        {meta.total_files ? ` · ${meta.consulted} of ${meta.total_files} files` : ''}
        {' · '}
        {depth}
        {ms ? ` · ${ms}` : ''}
        {meta.cached ? ' · cached' : ''}
      </span>
      {meta.sources.length ? (
        <details className="ask-grounding__details">
          <summary>Sources</summary>
          <ul>
            {meta.sources.map((source, index) => (
              <li key={`${source.file}-${index}`}>
                <span title={source.file}>
                  {source.title || source.file.split('/').pop()}
                  {source.section ? ` → ${source.section}` : ''}
                </span>
                {source.page ? <span>p. {source.page}</span> : null}
                <button
                  type="button"
                  className="knowledge-link"
                  onClick={() => {
                    if (source.source_id) {
                      window.dispatchEvent(
                        new CustomEvent('palimind:open-source', {
                          detail: { sourceId: source.source_id },
                        }),
                      );
                    } else if (source.file) {
                      window.dispatchEvent(
                        new CustomEvent('palimind:open-knowledge-source', {
                          detail: { path: source.file },
                        }),
                      );
                    }
                  }}
                >
                  open
                </button>
                {source.url ? (
                  <a href={source.url} target="_blank" rel="noreferrer">
                    original
                  </a>
                ) : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

export default function StreamingMessage({
  state,
  messageIndex,
  onOpenArtifact,
  onOpenVideo,
}: {
  state: StreamState;
  messageIndex: number;
  onOpenArtifact: (artifactId: string) => void;
  onOpenVideo?: (target: VideoTarget) => void;
}) {
  const hasAnswer = Boolean(state.answer || state.error);
  const content = state.error
    ? `${state.answer}${state.answer ? '\n\n' : ''}**Error:** ${state.error}`
    : state.answer;
  return (
    <div className="live-answer">
      {state.progress.length > 0 && (
        <div className="live-notes" aria-label="Agent updates">
          {state.progress.map((note, index) => (
            <div className="live-notes__bubble" key={`${index}-${note.slice(0, 24)}`}>
              <CollapsibleMessage content={note} messageIndex={messageIndex} fold={false} />
            </div>
          ))}
        </div>
      )}
      {hasAnswer && (
        <CollapsibleMessage
          content={content}
          citations={state.citations ?? undefined}
          messageIndex={messageIndex}
          streaming={state.status === 'streaming'}
          onOpenArtifact={onOpenArtifact}
        />
      )}
      <SourcesPanel
        citations={state.citations}
        textCitations={state.textCitations}
        mediaCitations={state.mediaCitations}
        legacySources={state.sources}
        onOpenVideo={onOpenVideo}
      />
      {state.askMeta ? (
        <AskGroundingFooter
          meta={state.askMeta}
          timings={state.askTimings}
          settled={state.status !== 'streaming'}
        />
      ) : null}
      <LiveRunFooter
        usage={state.usage}
        escalation={state.escalation}
        suggestions={state.suggestions}
        settled={state.status !== 'streaming'}
      />
    </div>
  );
}
