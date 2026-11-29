import { useEffect } from 'react';

/**
 * Motion preference: system, full or reduced. The value is applied as
 * `html[data-motion]` and read by the shared reduced-motion rules.
 */
export const MOTION_KEY = 'palimind:motion';

export type MotionSetting = 'system' | 'full' | 'reduced';

export function readMotion(): MotionSetting {
  if (typeof localStorage === 'undefined') return 'system';
  try {
    const value = localStorage.getItem(MOTION_KEY);
    return value === 'full' || value === 'reduced' ? value : 'system';
  } catch {
    return 'system';
  }
}

export function applyMotion(value: MotionSetting): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.motion = value;
  try {
    localStorage.setItem(MOTION_KEY, value);
  } catch {
    // Storage may be unavailable; the attribute still applies this session.
  }
}

/** Called once from the app root. */
export function useMotion(): void {
  useEffect(() => {
    document.documentElement.dataset.motion = readMotion();
  }, []);
}
