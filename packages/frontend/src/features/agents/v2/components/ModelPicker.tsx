import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Input, Select } from '../../../../ui/primitives';
import { loadModelCatalog, modelCatalogFetchedAt } from '../modelCatalog';
import type { ModelCatalogRowV2 } from '../types';

/**
 * Provider model picker backed by the merged v2 catalog.
 *
 * The catalog is cached for a day (see `modelCatalog.ts`); the refresh button
 * forces a new read. If a provider has no catalog (or the key is missing) the
 * field falls back to free text so an agent can still be configured.
 */
export default function ModelPicker({
  provider,
  value,
  onChange,
  placeholder = 'Model',
}: {
  provider: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
}) {
  const [models, setModels] = useState<ModelCatalogRowV2[]>([]);
  const [loading, setLoading] = useState(false);
  const [fetchedAt, setFetchedAt] = useState<number | null>(() => modelCatalogFetchedAt(provider));

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    loadModelCatalog(provider)
      .then((rows) => {
        if (cancelled) return;
        setModels(rows);
        setFetchedAt(modelCatalogFetchedAt(provider));
      })
      .catch(() => {
        if (!cancelled) setModels([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [provider]);

  const refresh = async () => {
    setLoading(true);
    try {
      const rows = await loadModelCatalog(provider, { force: true });
      setModels(rows);
      setFetchedAt(modelCatalogFetchedAt(provider));
    } catch {
      setModels([]);
    } finally {
      setLoading(false);
    }
  };

  const options = models.filter((model) => !provider || model.provider === provider);
  const known = options.some((model) => model.id === value);
  const hint = fetchedAt
    ? `Refreshes daily · last ${new Date(fetchedAt).toLocaleDateString()}`
    : 'Refreshes daily';

  if (options.length === 0) {
    return (
      <Input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={loading ? 'Loading models…' : placeholder}
        title={hint}
      />
    );
  }

  return (
    <div className="a2-model-picker">
      <Select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        aria-label={placeholder}
        title={hint}
      >
        <option value="">Select a model…</option>
        {value && !known && <option value={value}>{value}</option>}
        {options.map((model) => (
          <option key={`${model.provider}:${model.id}`} value={model.id}>
            {model.name && model.name !== model.id ? `${model.name} · ${model.id}` : model.id}
          </option>
        ))}
      </Select>
      <button
        type="button"
        className="a2-model-picker__refresh"
        onClick={() => void refresh()}
        disabled={loading}
        title="Refresh models now"
        aria-label="Refresh models"
      >
        <RefreshCw size={12} />
      </button>
    </div>
  );
}
