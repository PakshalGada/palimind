#!/usr/bin/env node
// Cross-platform Tauri pre-build hook.
//
// Builds the web bundle for every target. On Linux it also builds and stages
// the palimind-desktop sidecar (AT-SPI2 + kernel input). Windows and macOS do
// not have a native sidecar yet, so computer use stays a Linux-only surface
// while the rest of the app builds normally.

import { existsSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const isWindows = process.platform === 'win32';
const npm = isWindows ? 'npm.cmd' : 'npm';
const python =
  process.env.PYTHON ||
  (isWindows
    ? join(root, '.venv', 'Scripts', 'python.exe')
    : join(root, '.venv', 'bin', 'python'));
const pythonCommand = existsSync(python) ? python : isWindows ? 'python' : 'python3';

function run(command, args, cwd = root) {
  const result = spawnSync(command, args, {
    cwd,
    stdio: 'inherit',
    env: process.env,
    // npm is a .cmd shim on Windows, which Node can only launch via a shell.
    shell: isWindows,
  });
  if (result.status !== 0) {
    process.exit(result.status ?? 1);
  }
}

console.log('[prepare-desktop] Building frontend…');
run(npm, ['run', 'build', '--prefix', 'packages/frontend']);

if (process.env.PALIMIND_SKIP_BACKEND_BUNDLE === '1') {
  console.log('[prepare-desktop] Skipping bundled Python backend (PALIMIND_SKIP_BACKEND_BUNDLE=1).');
} else {
  console.log('[prepare-desktop] Bundling Python backend…');
  run(pythonCommand, [join(root, 'scripts', 'bundle_backend.py')]);
}

if (process.platform === 'linux') {
  console.log('[prepare-desktop] Building Linux desktop-native sidecar…');
  run('bash', [join(root, 'scripts', 'build-desktop-native.sh')]);
} else {
  console.log(
    `[prepare-desktop] Skipping desktop-native sidecar on ${process.platform} (Linux-only).`,
  );
}

console.log('[prepare-desktop] Done.');
