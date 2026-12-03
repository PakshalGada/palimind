#!/usr/bin/env node
// Keep feature folders from becoming a tangled graph.
//
// A feature may import shared code (`ui/`, `api/`, `lib/`, `app/`) and its own
// files, but not another feature's internals. Cross-feature reuse belongs in a
// shared module, not in a direct import.

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const src = join(root, 'packages', 'frontend', 'src');
const featuresDir = join(src, 'features');

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) walk(full, out);
    else if (/\.(tsx?|jsx?)$/.test(entry)) out.push(full);
  }
  return out;
}

function featureOf(path) {
  const rel = relative(featuresDir, path).split(sep);
  return rel[0] === '..' ? null : rel[0];
}

// Deliberate composition points. Chat can open the research workspace as a
// dialog; keeping the exception explicit stops the rule from quietly eroding.
const ALLOWED = new Map([
  ['features/chat/ChatResearchDialog.tsx', new Set(['research'])],
  ['features/chat/DataModeDialog.tsx', new Set(['artifacts'])],
]);

const problems = [];

for (const file of walk(featuresDir)) {
  const owner = featureOf(file);
  if (!owner) continue;
  const rel = relative(src, file).split(sep).join('/');
  const allowed = ALLOWED.get(rel);
  const text = readFileSync(file, 'utf8');
  for (const match of text.matchAll(/(?:from\s+|import\s*\()['"]([^'"]+)['"]/g)) {
    const spec = match[1];
    if (!spec.startsWith('.')) continue;
    const target = resolve(dirname(file), spec);
    const targetFeature = featureOf(target);
    if (targetFeature && targetFeature !== owner && !allowed?.has(targetFeature)) {
      problems.push(`${rel} imports ${spec} (${owner} → ${targetFeature})`);
    }
  }
}

if (problems.length) {
  console.error('Cross-feature imports are not allowed:');
  for (const problem of problems) console.error(`  ${problem}`);
  process.exit(1);
}
console.log('import boundaries: clean');
