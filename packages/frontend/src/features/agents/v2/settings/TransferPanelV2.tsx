import { useState } from 'react';
import { Button, Field, Input, Select } from '../../../../ui/primitives';
import { agentsV2Api } from '../api/agentsApi';
import { refreshAgents } from '../store/agentsStore';
import type { TransferPreviewV2 } from '../types';

function errorText(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason || 'Transfer failed');
}

function PlanTable({ preview }: { preview: TransferPreviewV2 }) {
  return (
    <div className="a2-transfer__plan">
      <p className="a2-settings__hint">
        {preview.count} agent(s) · {preview.secrets_removed} secret(s) removed ·{' '}
        {preview.conflict}
      </p>
      <ul className="a2-list">
        {preview.agents.map((item) => (
          <li key={`${item.name}-${item.target_name}`} className="a2-list__item">
            <span>{item.target_name || item.name}</span>
            <span className="a2-mono">{item.action}</span>
            <span className="a2-mono">
              {item.triggers} routines · {item.memories} memories
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function TransferPanelV2({
  agentId,
  agentName,
}: {
  agentId: string;
  agentName: string;
}) {
  const [conflict, setConflict] = useState('rename');
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<TransferPreviewV2 | null>(null);
  const [remoteUrl, setRemoteUrl] = useState('');
  const [token, setToken] = useState('');
  const [remotePreview, setRemotePreview] = useState<TransferPreviewV2 | null>(null);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  function reset() {
    setMessage('');
    setError('');
  }

  async function exportAgent() {
    reset();
    setBusy('export');
    try {
      const blob = await agentsV2Api.exportAgentArchive([agentId]);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${agentName || agentId}.palimind.zip`;
      link.click();
      URL.revokeObjectURL(url);
      setMessage('Archive downloaded.');
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy('');
    }
  }

  async function previewFile() {
    if (!file) return;
    reset();
    setBusy('preview');
    try {
      setPreview(await agentsV2Api.previewAgentImport(file, conflict));
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy('');
    }
  }

  async function importFile() {
    if (!file) return;
    reset();
    setBusy('import');
    try {
      await agentsV2Api.importAgentArchive(file, conflict);
      await refreshAgents();
      setMessage('Archive imported.');
      setPreview(null);
      setFile(null);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy('');
    }
  }

  async function pull(dryRun: boolean) {
    reset();
    setBusy(dryRun ? 'preview-remote' : 'pull');
    try {
      const result = await agentsV2Api.pullAgents({
        url: remoteUrl,
        token,
        conflict,
        dry_run: dryRun,
      });
      setRemotePreview(result.preview);
      if (!dryRun) {
        await refreshAgents();
        setMessage(`Pulled ${result.preview.count} agent(s) from ${result.remote}.`);
      }
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy('');
    }
  }

  async function push() {
    reset();
    setBusy('push');
    try {
      const result = await agentsV2Api.pushAgents({
        url: remoteUrl,
        token,
        agent_ids: [agentId],
        conflict,
      });
      setMessage(`Pushed ${agentName || agentId} to ${result.remote}.`);
    } catch (reason) {
      setError(errorText(reason));
    } finally {
      setBusy('');
    }
  }

  return (
    <section className="a2-settings__section a2-transfer">
      <h3 className="a2-panel__title">Transfer</h3>
      <p className="a2-settings__hint">
        Move this agent between PaliMind instances. Archives are staged and validated before
        anything is created; API keys, tokens and account references are removed.
      </p>

      <div className="a2-transfer__row">
        <Button size="sm" onClick={() => void exportAgent()} disabled={busy !== ''}>
          Export archive
        </Button>
      </div>

      <div className="a2-transfer__grid">
        <Field label="Import archive">
          <input
            type="file"
            accept=".zip,application/zip"
            onChange={(event) => {
              setFile(event.target.files?.[0] || null);
              setPreview(null);
            }}
          />
        </Field>
        <Field label="On name conflict">
          <Select value={conflict} onChange={(event) => setConflict(event.target.value)}>
            <option value="rename">Rename the incoming agent</option>
            <option value="skip">Skip it</option>
            <option value="overwrite">Overwrite the existing agent</option>
          </Select>
        </Field>
      </div>
      <div className="a2-transfer__row">
        <Button
          size="sm"
          variant="ghost"
          onClick={() => void previewFile()}
          disabled={!file || busy !== ''}
        >
          Preview import
        </Button>
        <Button
          size="sm"
          onClick={() => void importFile()}
          disabled={!file || !preview || busy !== ''}
        >
          Import {preview ? `${preview.count} agent(s)` : 'archive'}
        </Button>
      </div>
      {preview && <PlanTable preview={preview} />}

      <div className="a2-transfer__grid">
        <Field label="Remote instance URL">
          <Input
            value={remoteUrl}
            onChange={(event) => setRemoteUrl(event.target.value)}
            placeholder="http://127.0.0.1:8001"
          />
        </Field>
        <Field label="Remote API token">
          <Input
            type="password"
            value={token}
            onChange={(event) => setToken(event.target.value)}
            placeholder="Bearer token from the other instance"
          />
        </Field>
      </div>
      <div className="a2-transfer__row">
        <Button
          size="sm"
          variant="ghost"
          onClick={() => void pull(true)}
          disabled={!remoteUrl || !token || busy !== ''}
        >
          Preview pull
        </Button>
        <Button
          size="sm"
          onClick={() => void pull(false)}
          disabled={!remoteUrl || !token || busy !== ''}
        >
          Pull to this instance
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => void push()}
          disabled={!remoteUrl || !token || busy !== ''}
        >
          Push this agent
        </Button>
      </div>
      {remotePreview && <PlanTable preview={remotePreview} />}
      {message && <p className="a2-settings__hint">{message}</p>}
      {error && <p className="a2-msg__error">{error}</p>}
    </section>
  );
}
