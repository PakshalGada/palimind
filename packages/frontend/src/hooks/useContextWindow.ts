import { useEffect, useState } from 'react';
import { api } from '../api';

/**
 * Context window for local chat models, resolved from the backend capability
 * table and cached per model. Falls back to the app's default `num_ctx` so the
 * context meter is meaningful even when Ollama is unreachable.
 */
export const DEFAULT_CONTEXT_WINDOW = 16384;

const cache = new Map<string, number>();
const inflight = new Map<string, Promise<number>>();

async function resolveContextWindow(model: string): Promise<number> {
    const cached = cache.get(model);
    if (cached) return cached;
    const pending = inflight.get(model);
    if (pending) return pending;
    const request = api.models
        .capabilities(model)
        .then((data) => {
            const value = Number(data.model?.context_window ?? 0);
            if (Number.isFinite(value) && value > 0) {
                cache.set(model, value);
                return value;
            }
            return 0;
        })
        .catch(() => 0)
        .finally(() => {
            inflight.delete(model);
        });
    inflight.set(model, request);
    return request;
}

export function useContextWindow(model: string | undefined): number {
    const key = String(model ?? '').trim();
    const [contextWindow, setContextWindow] = useState(() => cache.get(key) ?? 0);

    useEffect(() => {
        if (!key || key === 'Loading...') return;
        const cached = cache.get(key);
        if (cached) {
            setContextWindow(cached);
            return;
        }
        let cancelled = false;
        void resolveContextWindow(key).then((value) => {
            if (!cancelled && value > 0) setContextWindow(value);
        });
        return () => {
            cancelled = true;
        };
    }, [key]);

    return contextWindow;
}
