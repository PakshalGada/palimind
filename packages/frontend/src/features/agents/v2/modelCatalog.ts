/**
 * Daily-cached model catalog for the Agent OS v2 pickers.
 *
 * The backend merges Ollama, OpenCode and OpenAI-compatible endpoints. The
 * list changes slowly, so one read per provider per day is enough; the picker
 * still offers a manual refresh. Cache failures are ignored because the
 * catalog is also available straight from the API.
 */

import { agentsV2Api } from './api/agentsApi';
import type { ModelCatalogRowV2 } from './types';

const DAY_MS = 24 * 60 * 60 * 1000;
const CACHE_PREFIX = 'palimind:v2:model-catalog:';

type CachedCatalog = {
  fetchedAt: number;
  models: ModelCatalogRowV2[];
};

export type LoadModelCatalogOptions = {
  /** Bypass the cached copy and fetch a fresh list. */
  force?: boolean;
};

export function modelCatalogKey(provider = ''): string {
  return `${CACHE_PREFIX}${provider || 'all'}`;
}

function readCache(provider: string): CachedCatalog | null {
  try {
    const raw = localStorage.getItem(modelCatalogKey(provider));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as CachedCatalog;
    if (!parsed || !Array.isArray(parsed.models)) return null;
    if (!Number.isFinite(parsed.fetchedAt)) return null;
    return parsed;
  } catch {
    return null;
  }
}

function writeCache(provider: string, models: ModelCatalogRowV2[]): void {
  try {
    localStorage.setItem(
      modelCatalogKey(provider),
      JSON.stringify({ fetchedAt: Date.now(), models } satisfies CachedCatalog),
    );
  } catch {
    // Storage is optional (private mode, quota); the picker still works.
  }
}

function dedupe(models: ModelCatalogRowV2[]): ModelCatalogRowV2[] {
  const seen = new Set<string>();
  const out: ModelCatalogRowV2[] = [];
  for (const model of models) {
    if (!model?.id) continue;
    const key = `${model.provider || ''}:${model.id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(model);
  }
  return out.sort((a, b) => {
    const provider = (a.provider || '').localeCompare(b.provider || '');
    if (provider !== 0) return provider;
    return (a.name || a.id).localeCompare(b.name || b.id);
  });
}

/** Return the cached catalog when it is younger than a day, else fetch. */
export async function loadModelCatalog(
  provider = '',
  options: LoadModelCatalogOptions = {},
): Promise<ModelCatalogRowV2[]> {
  const cached = readCache(provider);
  if (!options.force && cached && Date.now() - cached.fetchedAt < DAY_MS) {
    return cached.models;
  }

  const data = await agentsV2Api.models(provider);
  const models = dedupe(data.models || []);
  writeCache(provider, models);
  return models;
}

/** True when the cached copy for this provider is a day old or missing. */
export function modelCatalogNeedsRefresh(provider = ''): boolean {
  const cached = readCache(provider);
  return !cached || Date.now() - cached.fetchedAt >= DAY_MS;
}

/** When the cached copy was fetched, or null when there is none. */
export function modelCatalogFetchedAt(provider = ''): number | null {
  return readCache(provider)?.fetchedAt ?? null;
}

export function clearModelCatalog(provider = ''): void {
  try {
    localStorage.removeItem(modelCatalogKey(provider));
  } catch {
    // ignore
  }
}
