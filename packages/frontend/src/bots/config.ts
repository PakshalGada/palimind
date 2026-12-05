/* ==========================================================================
   bots/config.ts — Palimind-side configuration for the vendored "bots"
   library (src/vendor/bots). Persists a JSON-safe subset of BotOptions.
   ========================================================================== */

import {
  GLASSES,
  HATS,
  SHADINGS,
  palette,
  presets,
  types,
} from '../vendor/bots/index.js';
import type {
  BotGlasses,
  BotHat,
  BotShading,
  BotState,
  BotType,
} from '../vendor/bots/index';

export type { BotGlasses, BotHat, BotShading, BotState, BotType };

/** The persisted slice of the library's BotOptions. */
export interface BotAvatarConfig {
  type?: BotType;
  face?: 'eyes' | 'mouth';
  color?: string;
  ink?: string;
  brightness?: number;
  saturation?: number;
  shading?: BotShading;
  light?: number;
  shadow?: number;
  highlight?: number;
  rim?: number;
  spread?: number;
  depth?: number;
  furLength?: number;
  furDensity?: number;
  furFuzz?: number;
  furCurl?: number;
  furGravity?: number;
  hat?: BotHat;
  glasses?: BotGlasses;
  headphones?: boolean;
  bowTie?: boolean;
  accessoryColor?: string;
  blush?: boolean;
  blushColor?: string;
  eyeShine?: boolean;
  eyeSize?: number;
  eyeGap?: number;
  faceScale?: number;
  speed?: number;
  turn?: number;
  jumpEvery?: number;
  jumpHeight?: number;
  jumpTime?: number;
  jumpSpin?: number;
}

export const BOT_TYPES = types as BotType[];
export const BOT_SHADINGS = SHADINGS as BotShading[];
export const BOT_HATS = HATS as BotHat[];
export const BOT_GLASSES = GLASSES as BotGlasses[];
export const BOT_PALETTE = palette as Record<BotType, string>;
export const BOT_LABELS = Object.fromEntries(
  types.map((t) => [t, presets[t].label]),
) as Record<BotType, string>;

/** A friendly, colourful set of swatches for the avatar picker. */
export const BOT_COLORS = [
  '#e5484d',
  '#f76b15',
  '#f5a524',
  '#e2c541',
  '#99a300',
  '#46a758',
  '#12a594',
  '#00a2c7',
  '#0091ff',
  '#3e63dd',
  '#6e56cf',
  '#8e4ec6',
  '#ab4aba',
  '#d6409f',
  '#e93d82',
  '#f2555a',
  '#ff8a65',
  '#ffd166',
  '#7bdff2',
  '#4cc9f0',
  '#4361ee',
  '#b5179e',
  '#f72585',
  '#1c1c1c',
  '#6b6b6b',
  '#a1a1a1',
  '#d0d0d0',
  '#f0f0f0',
];

export interface BotPreset {
  id: string;
  name: string;
  config: BotAvatarConfig;
}

/** Ready-made characters inspired by the library's own lineup. */
export const BOT_PRESETS: BotPreset[] = [
  {
    id: 'mochi',
    name: 'Mochi',
    config: { type: 'cat', color: '#ff8a65', shading: 'fabric', hat: 'party', bowTie: true, blush: true },
  },
  {
    id: 'pixel',
    name: 'Pixel',
    config: { type: 'droid', color: '#4cc9f0', shading: 'plastic', glasses: 'round', headphones: true },
  },
  {
    id: 'nova',
    name: 'Nova',
    config: { type: 'star', color: '#ffd166', shading: 'fabric', hat: 'crown', blush: true },
  },
  {
    id: 'pip',
    name: 'Pip',
    config: { type: 'clover', color: '#46a758', shading: 'smooth', bowTie: true, blush: true },
  },
  {
    id: 'boo',
    name: 'Boo',
    config: { type: 'ghost', color: '#c7b9ff', shading: 'fabric', blush: true },
  },
  {
    id: 'zeke',
    name: 'Zeke',
    config: { type: 'alien', color: '#12a594', shading: 'plastic', glasses: 'shades' },
  },
  {
    id: 'milo',
    name: 'Milo',
    config: { type: 'mech', color: '#6e56cf', shading: 'crisp', hat: 'beanie', headphones: true },
  },
  {
    id: 'luna',
    name: 'Luna',
    config: { type: 'drop', color: '#3e63dd', shading: 'plastic', hat: 'beret', bowTie: true, blush: true },
  },
];

function pick<T>(arr: readonly T[]): T {
  return arr[Math.floor(Math.random() * arr.length)];
}

function hashSeed(seed: string): number {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i++) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function mulberry32(a: number) {
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Deterministic look for a seed string (used for transient activity avatars). */
export function configFromSeed(seed: string): BotAvatarConfig {
  const rand = mulberry32(hashSeed(seed || 'palimind'));
  const choose = <T,>(arr: readonly T[]): T => arr[Math.floor(rand() * arr.length) % arr.length];
  const type = choose(BOT_TYPES);
  return {
    type,
    color: choose(BOT_COLORS),
    shading: choose(BOT_SHADINGS),
    hat: choose(BOT_HATS),
    glasses: choose(BOT_GLASSES),
    blush: rand() < 0.5,
  };
}

/** A fresh random look for "Shuffle". */
export function randomBotConfig(): BotAvatarConfig {
  const type = pick(BOT_TYPES);
  return {
    type,
    color: pick(BOT_COLORS),
    shading: pick(BOT_SHADINGS),
    hat: pick(BOT_HATS),
    glasses: pick(BOT_GLASSES),
    headphones: Math.random() < 0.2,
    bowTie: Math.random() < 0.45,
    blush: Math.random() < 0.55,
    eyeShine: true,
  };
}

/** Map an agent's runtime status to a bot state. */
export function botStateFor(agent: { running?: boolean; enabled?: boolean }): BotState {
  if (agent.running) return 'working';
  if (agent.enabled === false) return 'sleeping';
  return 'default';
}

/**
 * Avatar payload stored on an Agent OS v2 agent.
 *
 * `kind` is the discriminator (`bot` canvas avatar vs. uploaded image);
 * `config` is the JSON-safe slice of bot options. The older `type` key is
 * accepted too, because v2 agents seeded before this change carry
 * `{ "type": "bot" }` and legacy imports may still hold a BotType there.
 */
export interface AgentAvatarV2 {
  kind?: 'bot' | 'upload';
  type?: string;
  config?: BotAvatarConfig;
  upload?: string;
}

const AVATAR_META_KEYS = new Set(['kind', 'type', 'config', 'upload']);

export interface ResolvedAgentAvatar {
  kind: 'bot' | 'upload';
  config: BotAvatarConfig;
  upload: string;
}

/** Read any stored v2 avatar dict into the three values AgentAvatar needs. */
export function configFromV2Avatar(
  avatar?: AgentAvatarV2 | Record<string, unknown> | null,
): ResolvedAgentAvatar {
  const raw = (avatar || {}) as Record<string, unknown>;
  const kind: 'bot' | 'upload' =
    raw.kind === 'upload' || raw.type === 'upload' ? 'upload' : 'bot';
  const upload = typeof raw.upload === 'string' ? raw.upload : '';

  let config: BotAvatarConfig = {};
  if (raw.config && typeof raw.config === 'object') {
    config = { ...(raw.config as BotAvatarConfig) };
  } else {
    // Older/imported shapes keep the bot options at the top level.
    for (const [key, value] of Object.entries(raw)) {
      if (AVATAR_META_KEYS.has(key)) continue;
      (config as Record<string, unknown>)[key] = value;
    }
  }

  if (
    !config.type &&
    typeof raw.type === 'string' &&
    (BOT_TYPES as string[]).includes(raw.type)
  ) {
    config.type = raw.type as BotType;
  }

  return { kind, config, upload };
}

/** Build the v2 avatar dict from a chosen bot config (or an upload). */
export function v2AvatarFromConfig(
  config: BotAvatarConfig,
  kind: 'bot' | 'upload' = 'bot',
  upload = '',
): AgentAvatarV2 {
  return { kind, type: kind, config: { ...config }, upload };
}

/** Bridge the legacy agent fields (`avatar_type`/`avatar_config`/`avatar_upload`). */
export function legacyAvatarToV2(value: {
  avatar_type?: string;
  avatar_config?: BotAvatarConfig;
  avatar_upload?: string;
}): AgentAvatarV2 {
  const kind = value.avatar_type === 'upload' ? 'upload' : 'bot';
  return {
    kind,
    type: kind,
    config: value.avatar_config ? { ...value.avatar_config } : {},
    upload: value.avatar_upload || '',
  };
}

export type AgentStatusV2Like =
  | 'idle'
  | 'working'
  | 'waiting'
  | 'scheduled'
  | 'paused'
  | 'disabled'
  | 'error';

/** Map an Agent OS v2 status to a bot animation state. */
export function botStateForV2(status?: AgentStatusV2Like | string): BotState {
  switch (status) {
    case 'working':
      return 'working';
    case 'waiting':
      return 'waiting';
    case 'paused':
    case 'disabled':
      return 'sleeping';
    case 'idle':
    case 'scheduled':
    case 'error':
    default:
      return 'default';
  }
}

/**
 * Map a run's status to a bot state for the chat assistant avatar.
 * reasoning → thinking · awaiting approval → waiting · steps running → working · done → default.
 */
export function botStateForRun(run: {
  status:
    | 'idle'
    | 'thinking'
    | 'working'
    | 'awaiting_approval'
    | 'awaiting_input'
    | 'done'
    | 'stopped'
    | 'error';
}): BotState {
  switch (run.status) {
    case 'thinking':
      return 'thinking';
    case 'working':
      return 'working';
    case 'awaiting_approval':
    case 'awaiting_input':
      return 'waiting';
    case 'error':
      return 'default';
    default:
      return 'default';
  }
}
