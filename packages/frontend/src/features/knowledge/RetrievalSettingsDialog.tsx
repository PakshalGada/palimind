import { useCallback, useEffect, useState } from 'react';
import { Save } from 'lucide-react';
import { api } from '../../api';
import { useApp } from '../../AppContext';
import { Dialog, SkeletonList } from '../../ui/primitives';
import type { DocumentSettings } from '../../types';

interface Props {
  open: boolean;
  scope: string;
  onClose: () => void;
  onSaved?: () => void;
}

const TOGGLES: { key: keyof DocumentSettings; label: string; hint: string }[] = [
  { key: 'rerank', label: 'Cross-encoder rerank', hint: 'Higher precision, slower retrieval on CPU.' },
  { key: 'query_rewrite', label: 'Query rewriting', hint: 'Expand the question into alternate phrasings.' },
  { key: 'parent_retrieval', label: 'Parent-section retrieval', hint: 'Return the whole section around a matched chunk.' },
  { key: 'mmr', label: 'MMR diversity', hint: 'Avoid repeating near-identical passages.' },
  { key: 'summary_search', label: 'Document summaries', hint: 'Use per-file summaries as a retrieval lane.' },
  { key: 'build_graph', label: 'Build knowledge graph', hint: 'Extract entities and relations during sync.' },
  { key: 'summarise', label: 'Summarise files', hint: 'Generate a short summary for each indexed file.' },
  { key: 'auto_reindex', label: 'Auto reindex', hint: 'Reindex changed files automatically.' },
];

export default function RetrievalSettingsDialog({ open, scope, onClose, onSaved }: Props) {
  const { addToast } = useApp();
  const [settings, setSettings] = useState<DocumentSettings | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.document.config(scope);
      if (data.error) addToast(data.error, { tone: 'error' });
      else setSettings(data);
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not load settings.', { tone: 'error' });
    } finally {
      setLoading(false);
    }
  }, [scope, addToast]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const patch = (changes: Partial<DocumentSettings>) => {
    setSettings((current) => (current ? { ...current, ...changes } : current));
  };

  const save = async () => {
    if (!settings) return;
    setSaving(true);
    try {
      const data = await api.document.updateConfig(
        {
          agentic_rag: settings.agentic_rag,
          retrieval_limit: Number(settings.retrieval_limit ?? 15),
          retrieval_candidate_depth: Number(settings.retrieval_candidate_depth ?? 50),
          context_token_budget: settings.context_token_budget
            ? Number(settings.context_token_budget)
            : null,
          parent_max_tokens: Number(settings.parent_max_tokens ?? 1500),
          mmr_per_file_cap: Number(settings.mmr_per_file_cap ?? 2),
          mmr_lambda: Number(settings.mmr_lambda ?? 0.6),
          rerank: Boolean(settings.rerank),
          query_rewrite: Boolean(settings.query_rewrite),
          parent_retrieval: Boolean(settings.parent_retrieval),
          mmr: Boolean(settings.mmr),
          summary_search: Boolean(settings.summary_search),
          build_graph: Boolean(settings.build_graph),
          summarise: Boolean(settings.summarise),
          auto_reindex: Boolean(settings.auto_reindex),
        },
        scope,
      );
      if (data.error) {
        addToast(data.error, { tone: 'error' });
        return;
      }
      addToast('Retrieval settings saved', { tone: 'success' });
      onSaved?.();
      onClose();
    } catch (e) {
      addToast(e instanceof Error ? e.message : 'Could not save settings.', { tone: 'error' });
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Retrieval settings"
      subtitle="These apply to Ask and to every answer grounded in this scope."
      width={720}
      footer={
        <>
          <button type="button" className="ui-btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="ui-btn ui-btn--primary"
            disabled={saving || !settings}
            onClick={() => void save()}
          >
            <Save size={13} /> {saving ? 'Saving…' : 'Save settings'}
          </button>
        </>
      }
    >
      {loading || !settings ? (
        <SkeletonList rows={6} avatar={false} />
      ) : (
        <div className="space-settings">
          <section className="space-settings__section">
            <h4>Context and candidates</h4>
            <div className="knowledge-settings">
              <label className="knowledge-setting">
                <span className="knowledge-setting__label">Passages returned</span>
                <input
                  className="ui-input"
                  type="number"
                  min={1}
                  max={100}
                  value={Number(settings.retrieval_limit ?? 15)}
                  onChange={(e) => patch({ retrieval_limit: Number(e.target.value) })}
                />
                <span className="knowledge-setting__hint">How many passages Ask receives.</span>
              </label>
              <label className="knowledge-setting">
                <span className="knowledge-setting__label">Candidate depth</span>
                <input
                  className="ui-input"
                  type="number"
                  min={5}
                  max={500}
                  value={Number(settings.retrieval_candidate_depth ?? 50)}
                  onChange={(e) => patch({ retrieval_candidate_depth: Number(e.target.value) })}
                />
                <span className="knowledge-setting__hint">Candidates considered before ranking.</span>
              </label>
              <label className="knowledge-setting">
                <span className="knowledge-setting__label">Context token budget</span>
                <input
                  className="ui-input"
                  type="number"
                  min={500}
                  max={20000}
                  placeholder="Default"
                  value={settings.context_token_budget ?? ''}
                  onChange={(e) =>
                    patch({ context_token_budget: e.target.value ? Number(e.target.value) : null })
                  }
                />
                <span className="knowledge-setting__hint">Empty uses the built-in budget.</span>
              </label>
              <label className="knowledge-setting">
                <span className="knowledge-setting__label">Parent section cap (tokens)</span>
                <input
                  className="ui-input"
                  type="number"
                  min={200}
                  max={8000}
                  value={Number(settings.parent_max_tokens ?? 1500)}
                  onChange={(e) => patch({ parent_max_tokens: Number(e.target.value) })}
                />
                <span className="knowledge-setting__hint">Larger sections fall back to the matched chunk.</span>
              </label>
              <label className="knowledge-setting">
                <span className="knowledge-setting__label">MMR per-file cap</span>
                <input
                  className="ui-input"
                  type="number"
                  min={1}
                  max={20}
                  value={Number(settings.mmr_per_file_cap ?? 2)}
                  onChange={(e) => patch({ mmr_per_file_cap: Number(e.target.value) })}
                />
                <span className="knowledge-setting__hint">Diversity limit per file.</span>
              </label>
              <label className="knowledge-setting">
                <span className="knowledge-setting__label">MMR lambda</span>
                <input
                  className="ui-input"
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={Number(settings.mmr_lambda ?? 0.6)}
                  onChange={(e) => patch({ mmr_lambda: Number(e.target.value) })}
                />
                <span className="knowledge-setting__hint">Higher values favor relevance over diversity.</span>
              </label>
              <label className="knowledge-setting">
                <span className="knowledge-setting__label">Agentic retrieval</span>
                <select
                  className="ui-select"
                  value={settings.agentic_rag ?? 'auto'}
                  onChange={(e) => patch({ agentic_rag: e.target.value })}
                >
                  <option value="auto">Auto</option>
                  <option value="always">Always</option>
                  <option value="off">Off</option>
                </select>
                <span className="knowledge-setting__hint">Deep, multi-hop retrieval for complex questions.</span>
              </label>
            </div>
          </section>

          <section className="space-settings__section">
            <h4>Lanes and indexing</h4>
            <div className="knowledge-settings">
              {TOGGLES.map((item) => (
                <label key={String(item.key)} className="knowledge-setting">
                  <span className="knowledge-setting__label">{item.label}</span>
                  <span className="space-settings__check">
                    <input
                      type="checkbox"
                      checked={Boolean(settings[item.key])}
                      onChange={(e) => patch({ [item.key]: e.target.checked })}
                    />
                    <span className="knowledge-setting__hint">{item.hint}</span>
                  </span>
                </label>
              ))}
            </div>
          </section>
        </div>
      )}
    </Dialog>
  );
}
