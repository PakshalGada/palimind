#!/usr/bin/env node
// Fail when the version-bearing manifests drift apart.
//
// PyPI package, npm workspace metadata, the Tauri config and the Rust crate
// all describe the same product. Release automation bumps all of them; this
// check catches a missed one before it becomes an installer labelled with the
// wrong version.

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

function read(rel) {
  return readFileSync(join(root, rel), 'utf8');
}

function jsonVersion(rel) {
  return JSON.parse(read(rel)).version;
}

function tomlVersion(rel) {
  const match = read(rel).match(/^version\s*=\s*"([^"]+)"/m);
  if (!match) throw new Error(`No version found in ${rel}`);
  return match[1];
}

const manifests = [
  ['packages/backend/pyproject.toml', () => tomlVersion('packages/backend/pyproject.toml')],
  ['package.json', () => jsonVersion('package.json')],
  ['packages/frontend/package.json', () => jsonVersion('packages/frontend/package.json')],
  ['apps/desktop/package.json', () => jsonVersion('apps/desktop/package.json')],
  ['apps/desktop/src-tauri/tauri.conf.json', () => jsonVersion('apps/desktop/src-tauri/tauri.conf.json')],
  ['apps/desktop/src-tauri/Cargo.toml', () => tomlVersion('apps/desktop/src-tauri/Cargo.toml')],
];

const versions = manifests.map(([name, get]) => ({ name, version: get() }));
const expected = versions[0].version;
const drifted = versions.filter((v) => v.version !== expected);

if (drifted.length) {
  console.error(`Version drift: expected ${expected} from ${versions[0].name}`);
  for (const v of drifted) console.error(`  ${v.name}: ${v.version}`);
  process.exit(1);
}

console.log(`version check: ${expected} across ${versions.length} manifests`);
