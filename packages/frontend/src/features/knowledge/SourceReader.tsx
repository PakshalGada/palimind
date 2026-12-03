import { useEffect, useMemo, useState } from 'react';
import {
  Check,
  ExternalLink,
  Eye,
  EyeOff,
  Plus,
  RefreshCw,
  Star,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import { Dialog } from '../../ui/primitives';
import { formatMarkdown } from '../../utils/markdown';
import { relativeTime } from '../../utils/time';
import type { KnowledgeSource, SourceCollection } from '../../types';

const STATUS_LABEL: Record<string, string> = {
  queued: 'Queued',
  fetching: 'Fetching',
  extracting: 'Extracting',
  writing: 'Saving',
  ready: 'Saved',
  indexing: 'Indexing',
  indexed: 'Indexed',
  failed: 'Failed',
  blocked: 'Blocked',
  not_modified: 'Up to date',
};

function stripFrontMatter(text: string): string {
  if (!text.startsWith('---')) return text;
  return text.replace(/^---\s*\n[\s\S]*?\n---\s*\n?/, '');
}

function statusTone(status: string): string {
  if (status === 'ready' || status === 'indexed') return 'ok';
  if (status === 'failed' || status === 'blocked') return 'error';
  if (STATUS_LABEL[status] && status !== 'ready') return 'warn';
  return 'idle';
}

interface Props {
  spaceId: string;
  source: KnowledgeSource;
  content: string;
  related: KnowledgeSource[];
  collections: { id: string; name: string }[];
  allCollections: SourceCollection[];
  onClose: () => void;
  onUpdated: (source: KnowledgeSource) => void;
  onRefresh: () => void;
  onReindex: () => void;
  onRemove: () => void;
  onOpenRelated: (source: KnowledgeSource) => void;
  onCollectionsChanged: () => void;
}

export default function SourceReader({
  spaceId,
  source,
  content,
  related,
  collections,
  allCollections,
  onClose,
  onUpdated,
  onRefresh,
  onReindex,
  onRemove,
  onOpenRelated,
  onCollectionsChanged,
}: Props) {
  const { addToast } = useApp();
  const [note, setNote] = useState(source.note || '');
  const [tags, setTags] = useState<string[]>(source.tags || []);
  const [tagDraft, setTagDraft] = useState('');
  const [collectionDraft, setCollectionDraft] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setNote(source.note || '');
    setTags(source.tags || []);
    setTagDraft('');
    setCollectionDraft('');
    // Reset only when the reader switches sources; saving a note or tag must
    // not clobber an edit that is still in the textarea.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source.id]);

  const html = useMemo(
    () => formatMarkdown(stripFrontMatter(content), {}),
    [content],
  );

  const update = async (changes: Parameters<typeof api.spaces.sources.update>[2]) => {
    setBusy(true);
    try {
      const data = await api.spaces.sources.update(spaceId, source.id, changes);
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      if (data.source) onUpdated(data.source);
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not update the source.', { tone: 'error' });
    } finally {
      setBusy(false);
    }
  };

  const addTag = () => {
    const value = tagDraft.trim().replace(/^#/, '');
    if (!value) return;
    const next = tags.includes(value) ? tags : [...tags, value];
    setTagDraft('');
    setTags(next);
    void update({ tags: next });
  };

  const removeTag = (tag: string) => {
    const next = tags.filter((item) => item !== tag);
    setTags(next);
    void update({ tags: next });
  };

  const availableCollections = allCollections.filter(
    (item) => !collections.some((current) => current.id === item.id),
  );

  const addCollection = async (collectionId: string) => {
    if (!collectionId) return;
    try {
      const data = await api.spaces.collections.addSource(spaceId, source.id, collectionId);
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      setCollectionDraft('');
      addToast('Added to collection', { tone: 'success' });
      onCollectionsChanged();
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not add to the collection.', { tone: 'error' });
    }
  };

  const removeCollection = async (collectionId: string) => {
    try {
      const data = await api.spaces.collections.removeSource(spaceId, source.id, collectionId);
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      onCollectionsChanged();
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not remove from the collection.', {
        tone: 'error',
      });
    }
  };

  return (
    <Dialog
      open
      onClose={onClose}
      title={source.title || source.url || 'Source'}
      subtitle={
        source.site
          ? `${source.site}${source.published_at ? ` · ${source.published_at.slice(0, 10)}` : ''}`
          : source.kind
      }
      width={860}
      footer={
        <>
          {source.url ? (
            <a className="ui-btn" href={source.url} target="_blank" rel="noreferrer">
              <ExternalLink size={13} /> Open original
            </a>
          ) : null}
          {source.file_path ? (
            <button
              type="button"
              className="ui-btn"
              onClick={() => {
                onClose();
                window.dispatchEvent(
                  new CustomEvent('palimind:open-knowledge-source', {
                    detail: { path: source.file_path },
                  }),
                );
              }}
            >
              Files
            </button>
          ) : null}
          <button
            type="button"
            className="ui-btn"
            title={source.favorite ? 'Remove favourite' : 'Favourite'}
            onClick={() => void update({ favorite: !source.favorite })}
          >
            <Star size={13} fill={source.favorite ? 'currentColor' : 'none'} />{' '}
            {source.favorite ? 'Favourited' : 'Favourite'}
          </button>
          <button
            type="button"
            className="ui-btn"
            title={source.redacted ? 'Show content' : 'Hide content'}
            onClick={() => void update({ redacted: !source.redacted })}
          >
            {source.redacted ? <Eye size={13} /> : <EyeOff size={13} />}{' '}
            {source.redacted ? 'Unredact' : 'Redact'}
          </button>
          <button type="button" className="ui-btn" onClick={onReindex}>
            <RefreshCw size={13} /> Reindex
          </button>
          <button type="button" className="ui-btn ui-btn--primary" disabled={busy} onClick={() => void update({ note })}>
            Save note
          </button>
        </>
      }
    >
      <div className="source-reader">
        <div className="source-reader__meta">
          <span className={`knowledge-pill knowledge-pill--${statusTone(source.status)}`}>
            {STATUS_LABEL[source.status] || source.status}
          </span>
          {source.redacted ? (
            <span className="knowledge-pill knowledge-pill--error">Redacted</span>
          ) : source.local_only !== false ? (
            <span className="knowledge-pill knowledge-pill--ok">
              <Check size={10} /> Local only
            </span>
          ) : null}
          {source.author ? <span>By {source.author}</span> : null}
          {source.fetched_at ? <span>Saved {relativeTime(source.fetched_at)}</span> : null}
          {source.file_path ? (
            <code title={source.file_path}>{source.file_path}</code>
          ) : null}
        </div>

        <div className="source-reader__grid">
          <div className="source-reader__main">
            {source.redacted ? (
              <div className="knowledge-notice">
                <EyeOff size={15} />
                <span>
                  <strong>This source is redacted</strong>
                  <p>Its content is hidden from readers, exports and backups.</p>
                </span>
              </div>
            ) : content ? (
              <div
                className="source-reader__markdown"
                dangerouslySetInnerHTML={{ __html: html }}
              />
            ) : (
              <p className="knowledge-muted">No readable content was saved for this source.</p>
            )}

            {source.change_summary ? (
              <p className="knowledge-muted">Last change: {source.change_summary}</p>
            ) : null}
            {source.error ? (
              <p className="knowledge-warn">Error: {source.error}</p>
            ) : null}
          </div>

          <aside className="source-reader__side">
            <section className="source-reader__section">
              <h4>Your note</h4>
              <textarea
                className="ui-input"
                rows={3}
                value={note}
                placeholder="Why did you save this?"
                onChange={(e) => setNote(e.target.value)}
                onBlur={() => {
                  if (note !== (source.note || '')) void update({ note });
                }}
              />
            </section>

            <section className="source-reader__section">
              <h4>Tags</h4>
              <div className="knowledge-tags">
                {tags.map((tag) => (
                  <span key={tag} className="knowledge-tag source-reader__tag">
                    {tag}
                    <button
                      type="button"
                      aria-label={`Remove tag ${tag}`}
                      onClick={() => removeTag(tag)}
                    >
                      <X size={10} />
                    </button>
                  </span>
                ))}
                {!tags.length ? <span className="knowledge-muted">No tags yet.</span> : null}
              </div>
              <div className="source-reader__tag-input">
                <input
                  className="ui-input"
                  value={tagDraft}
                  placeholder="Add a tag"
                  onChange={(e) => setTagDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ',') {
                      e.preventDefault();
                      addTag();
                    }
                  }}
                />
                <button type="button" className="ui-btn ui-btn--sm" onClick={addTag}>
                  <Plus size={12} /> Add
                </button>
              </div>
            </section>

            <section className="source-reader__section">
              <h4>Collections</h4>
              <div className="knowledge-tags">
                {collections.length ? (
                  collections.map((collection) => (
                    <span key={collection.id} className="knowledge-tag source-reader__tag">
                      {collection.name}
                      <button
                        type="button"
                        aria-label={`Remove from ${collection.name}`}
                        onClick={() => void removeCollection(collection.id)}
                      >
                        <X size={10} />
                      </button>
                    </span>
                  ))
                ) : (
                  <span className="knowledge-muted">Not in a collection.</span>
                )}
              </div>
              {availableCollections.length ? (
                <select
                  className="ui-select"
                  value={collectionDraft}
                  onChange={(e) => {
                    setCollectionDraft(e.target.value);
                    void addCollection(e.target.value);
                  }}
                >
                  <option value="">Add to collection…</option>
                  {availableCollections.map((collection) => (
                    <option key={collection.id} value={collection.id}>
                      {collection.name}
                    </option>
                  ))}
                </select>
              ) : null}
            </section>

            {related.length ? (
              <section className="source-reader__section">
                <h4>Related sources</h4>
                <div className="knowledge-tags">
                  {related.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className="knowledge-tag source-reader__related"
                      title={item.url || item.file_path}
                      onClick={() => onOpenRelated(item)}
                    >
                      {item.title || item.url || 'Untitled'}
                    </button>
                  ))}
                </div>
              </section>
            ) : null}

            <section className="source-reader__section source-reader__actions">
              <button type="button" className="ui-btn ui-btn--sm" onClick={onRefresh}>
                <RefreshCw size={12} /> Refresh
              </button>
              <button type="button" className="ui-btn ui-btn--sm" onClick={onRemove}>
                <Trash2 size={12} /> Remove
              </button>
            </section>
          </aside>
        </div>
      </div>
    </Dialog>
  );
}
