import { useEffect, useRef, useState } from 'react';

/**
 * Per-conversation composer draft, persisted to localStorage so switching
 * sessions or reloading the window does not lose what the user was typing.
 */
export function useComposerDraft(sessionId: string | null) {
  const [value, setValue] = useState('');
  const draftKey = `palimind:draft:${sessionId ?? 'new'}`;
  const restoredRef = useRef<string | null>(null);

  useEffect(() => {
    if (restoredRef.current === draftKey) return;
    restoredRef.current = draftKey;
    try {
      setValue(localStorage.getItem(draftKey) ?? '');
    } catch {
      setValue('');
    }
  }, [draftKey]);

  useEffect(() => {
    try {
      if (value) localStorage.setItem(draftKey, value);
      else localStorage.removeItem(draftKey);
    } catch {
      // storage is optional
    }
  }, [draftKey, value]);

  return [value, setValue] as const;
}
