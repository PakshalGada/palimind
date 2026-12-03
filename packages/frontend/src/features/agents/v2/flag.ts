/** Feature flag for the Agent OS v2 shell. Legacy stays available for one release. */
export const AGENTS_V2_ENABLED =
  (import.meta.env.VITE_PALIMIND_AGENTS_V2 ?? '1') !== '0';
