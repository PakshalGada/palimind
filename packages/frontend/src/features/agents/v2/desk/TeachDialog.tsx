import { useEffect, useMemo, useState } from 'react';
import { Button, Dialog, Field, Input } from '../../../../ui/primitives';
import {
  dryRunTeach,
  refreshTeach,
  refreshTeachSession,
  replayTeach,
  saveTeach,
  startTeach,
  stopTeach,
  useAgentsV2,
} from '../store/agentsStore';
import type { TeachDraftV2, TeachSessionV2 } from '../types';

export default function TeachDialog({
  open,
  agentId,
  onClose,
}: {
  open: boolean;
  agentId: string;
  onClose: () => void;
}) {
  const state = useAgentsV2();
  const sessions = useMemo(
    () => state.teachSessions[agentId] || [],
    [state.teachSessions, agentId],
  );
  const [title, setTitle] = useState('');
  const [activeId, setActiveId] = useState('');
  const [busy, setBusy] = useState(false);
  const [dry, setDry] = useState<Record<string, unknown> | null>(null);
  const [replay, setReplay] = useState<Record<string, unknown> | null>(null);
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (!open) return;
    void refreshTeach(agentId);
    const latest = sessions[0];
    if (latest && !activeId) {
      setActiveId(latest.id);
      if (latest.status === 'recording') void refreshTeachSession(latest.id);
    }
  }, [open, agentId, sessions, activeId]);

  const session: TeachSessionV2 | null =
    state.teachSession[activeId] || sessions.find((item) => item.id === activeId) || null;
  const draft = useMemo(
    () => (session?.draft || {}) as TeachDraftV2,
    [session],
  );
  const steps = draft.steps || [];

  const start = async () => {
    setBusy(true);
    try {
      const created = await startTeach(agentId, title || 'Taught workflow');
      if (created) setActiveId(created.id);
      setDry(null);
      setReplay(null);
      setNotice('');
    } finally {
      setBusy(false);
    }
  };

  const stop = async () => {
    if (!session) return;
    setBusy(true);
    try {
      const updated = await stopTeach(session.id);
      if (updated) setActiveId(updated.id);
    } finally {
      setBusy(false);
    }
  };

  const runDry = async () => {
    if (!session) return;
    setBusy(true);
    try {
      setDry(await dryRunTeach(session.id));
    } finally {
      setBusy(false);
    }
  };

  const runReplay = async (dryRun: boolean) => {
    if (!session) return;
    setBusy(true);
    try {
      setReplay(await replayTeach(session.id, dryRun));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!session) return;
    setBusy(true);
    try {
      const result = await saveTeach(session.id);
      const skill = result?.skill as { id?: string } | undefined;
      setNotice(skill?.id ? `Saved as ${skill.id}` : 'Saved skill');
      await refreshTeachSession(session.id);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Teach a workflow"
      subtitle="Record the steps once, inspect the draft, dry-run it, then save a versioned skill."
      width={760}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Close</Button>
          {!session || session.status === 'saved' ? (
            <Button variant="primary" onClick={() => void start()} disabled={busy}>
              Start recording
            </Button>
          ) : session.status === 'recording' ? (
            <Button variant="primary" onClick={() => void stop()} disabled={busy}>
              Stop & draft
            </Button>
          ) : (
            <>
              <Button onClick={() => void runDry()} disabled={busy}>Dry run</Button>
              <Button onClick={() => void runReplay(true)} disabled={busy}>Replay dry-run</Button>
              <Button onClick={() => void runReplay(false)} disabled={busy}>Replay</Button>
              <Button variant="primary" onClick={() => void save()} disabled={busy}>Save skill</Button>
            </>
          )}
        </>
      }
    >
      <div className="a2-teach">
        {(!session || session.status === 'saved') && (
          <Field label="Workflow name">
            <Input
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="Check the Monday papers"
            />
          </Field>
        )}

        {session?.status === 'recording' && (
          <div className="a2-teach__recording">
            <p className="a2-teach__record-dot" aria-hidden="true" />
            <div>
              <strong>Recording</strong>
              <p className="a2-section__empty">
                Perform the workflow on the desk. {session.actions.length} action(s) captured.
                Typed secrets are redacted and become variables.
              </p>
            </div>
          </div>
        )}

        {session?.status === 'draft' && (
          <>
            <div className="a2-teach__head">
              <div>
                <h3 className="a2-teach__title">{draft.title || session.title}</h3>
                <p className="a2-section__empty">
                  {steps.length} step(s) · {Object.keys(draft.variables || {}).length} variable(s)
                </p>
              </div>
              {session.skill_id && <span className="a2-mono">{session.skill_id}</span>}
            </div>

            {draft.preconditions?.length > 0 && (
              <div className="a2-teach__section">
                <h4 className="a2-panel__title">Preconditions</h4>
                <ul className="a2-list">
                  {draft.preconditions.map((item) => <li key={item}>{item}</li>)}
                </ul>
              </div>
            )}

            <div className="a2-teach__section">
              <h4 className="a2-panel__title">Steps</h4>
              <ol className="a2-teach__steps">
                {steps.map((step, index) => (
                  <li key={step.id || index} className="a2-teach__step">
                    <span className="a2-mono">{step.tool}</span>
                    <span>{step.action}</span>
                    <span className="a2-teach__target">{step.target}</span>
                    {step.value && <span className="a2-mono">{step.value}</span>}
                    {step.sensitive && <span className="a2-chip">secret</span>}
                    {dry && (
                      <span className="a2-mono">
                        {String(((dry.steps as Record<string, unknown>[]) || [])[index]?.decision || '')}
                      </span>
                    )}
                  </li>
                ))}
              </ol>
            </div>

            {draft.variables && Object.keys(draft.variables).length > 0 && (
              <div className="a2-teach__section">
                <h4 className="a2-panel__title">Variables</h4>
                <ul className="a2-list">
                  {Object.entries(draft.variables).map(([name, info]) => (
                    <li key={name} className="a2-list__item">
                      <span className="a2-mono">{`{${name}}`}</span>
                      <span>{info.type}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {dry && (
              <div className="a2-teach__result">
                <strong>{String(dry.ready ? 'Ready' : 'Blocked')}</strong>
                <span>
                  {String(dry.needs_approval ? 'Some steps will ask for approval.' : 'No approvals needed.')}
                </span>
              </div>
            )}

            {replay && (
              <div className="a2-teach__result">
                <strong>{String(replay.status || '')}</strong>
                <span>
                  {replay.pending_step != null
                    ? `Paused at step ${Number(replay.pending_step) + 1}: ${String(replay.reason || '')}`
                    : `${((replay.results as unknown[]) || []).length} step(s) returned.`}
                </span>
              </div>
            )}

            {notice && <p className="a2-teach__notice">{notice}</p>}
          </>
        )}

        {session?.status === 'saved' && (
          <div className="a2-teach__result">
            <strong>Saved</strong>
            <span>{session.skill_id}</span>
          </div>
        )}

        {sessions.length > 1 && (
          <div className="a2-teach__section">
            <h4 className="a2-panel__title">Past recordings</h4>
            <ul className="a2-list">
              {sessions.slice(0, 6).map((item) => (
                <li key={item.id} className="a2-list__item">
                  <button type="button" className="a2-link" onClick={() => setActiveId(item.id)}>
                    {item.title || item.id}
                  </button>
                  <span className="a2-mono">{item.status}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {state.error && <div className="a2-form__error">{state.error}</div>}
      </div>
    </Dialog>
  );
}
