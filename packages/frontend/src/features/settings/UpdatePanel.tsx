import { useState } from 'react';
import { Button } from '../../ui/primitives';

function inTauri(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
}

/**
 * Desktop-only update check. Browsers get a hint instead of an error because
 * the same Settings screen is also served by the thin web client.
 */
export default function UpdatePanel() {
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);

  async function checkForUpdates() {
    if (!inTauri()) {
      setStatus('Automatic updates are available in the desktop app.');
      return;
    }
    setBusy(true);
    setStatus('Checking for updates…');
    try {
      const { check } = await import('@tauri-apps/plugin-updater');
      const update = await check();
      if (!update) {
        setStatus('You are on the latest version.');
        return;
      }
      setStatus(`Downloading ${update.version}…`);
      await update.downloadAndInstall();
      setStatus('Update installed. Restart PaliMind to finish.');
    } catch (error) {
      setStatus(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="settings-card">
      <div className="settings-card-title">Updates</div>
      <p className="settings-hint">
        Check for a signed desktop update. Updates are downloaded from the
        project’s GitHub releases and verified before installation.
      </p>
      <div className="settings-actions-row">
        <Button onClick={checkForUpdates} disabled={busy}>
          {busy ? 'Checking…' : 'Check for updates'}
        </Button>
        {status && <span className="settings-feedback">{status}</span>}
      </div>
    </div>
  );
}
