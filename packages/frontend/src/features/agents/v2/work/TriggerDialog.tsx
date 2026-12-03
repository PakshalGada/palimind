import { useEffect, useState } from 'react';
import { Button, Dialog, Field, Input, Select, TextArea } from '../../../../ui/primitives';
import { createTrigger, updateTrigger, useAgentsV2 } from '../store/agentsStore';
import type { GoalV2, TriggerV2 } from '../types';

export default function TriggerDialog({
  open,
  agentId,
  goals,
  trigger = null,
  onClose,
}: {
  open: boolean;
  agentId: string;
  goals: GoalV2[];
  trigger?: TriggerV2 | null;
  onClose: () => void;
}) {
  const state = useAgentsV2();
  const [kind, setKind] = useState('schedule');
  const [target, setTarget] = useState('agent');
  const [goalId, setGoalId] = useState('');
  const [schedule, setSchedule] = useState('0 9 * * 1');
  const [template, setTemplate] = useState('');
  const [autoRun, setAutoRun] = useState(true);
  const [highPriority, setHighPriority] = useState(false);
  const [quietStart, setQuietStart] = useState('');
  const [quietEnd, setQuietEnd] = useState('');
  const [missed, setMissed] = useState('skip');
  const [watchPath, setWatchPath] = useState('');
  const [eventType, setEventType] = useState('');
  const [secret, setSecret] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    const filter = (trigger?.filter || {}) as Record<string, unknown>;
    setKind(trigger?.kind || 'schedule');
    setTarget(trigger?.target_type || 'agent');
    setGoalId(trigger?.target_type === 'goal' ? trigger.target_id : '');
    setSchedule(trigger?.schedule || '0 9 * * 1');
    setTemplate(trigger?.template || '');
    setAutoRun(filter.auto_run !== false);
    setHighPriority(String(filter.priority || '') === 'high');
    const quiet = (trigger?.quiet_hours || {}) as Record<string, unknown>;
    setQuietStart(String(quiet.start || ''));
    setQuietEnd(String(quiet.end || ''));
    setMissed(trigger?.missed_run_policy || 'skip');
    setWatchPath(String(filter.path || ''));
    setEventType(String(filter.event_type || ''));
    setSecret(String(filter.secret || ''));
  }, [open, trigger]);

  const submit = async () => {
    setSaving(true);
    try {
      const filter: Record<string, unknown> = {
        auto_run: autoRun,
        priority: highPriority ? 'high' : '',
        path: kind === 'watcher' ? watchPath : undefined,
        event_type: kind === 'event' ? eventType : undefined,
        secret: kind === 'webhook' ? secret : undefined,
      };
      const payload: Record<string, unknown> = {
        kind,
        target_type: target,
        target_id: target === 'goal' ? goalId : agentId,
        schedule: kind === 'schedule' ? schedule : '',
        template,
        filter,
        quiet_hours:
          quietStart && quietEnd ? { start: quietStart, end: quietEnd, tz: 'UTC' } : {},
        missed_run_policy: missed,
      };
      if (trigger) {
        await updateTrigger(agentId, trigger.id, payload);
      } else {
        await createTrigger(agentId, payload);
      }
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={trigger ? 'Edit trigger' : 'New trigger'}
      subtitle="A trigger creates a queued task; it never runs an agent directly."
      width={640}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={() => void submit()} disabled={saving}>
            {saving ? 'Saving…' : trigger ? 'Save trigger' : 'Create trigger'}
          </Button>
        </>
      }
    >
      <div className="a2-form">
        <div className="a2-form__row">
          <Field label="Kind">
            <Select value={kind} onChange={(event) => setKind(event.target.value)}>
              <option value="schedule">Schedule</option>
              <option value="watcher">Watch a folder</option>
              <option value="event">Internal event</option>
              <option value="webhook">Webhook</option>
              <option value="manual">Manual only</option>
            </Select>
          </Field>
          <Field label="Target">
            <Select value={target} onChange={(event) => setTarget(event.target.value)}>
              <option value="agent">This agent</option>
              {goals.length > 0 && <option value="goal">A goal</option>}
            </Select>
          </Field>
        </div>

        {target === 'goal' && (
          <Field label="Goal">
            <Select value={goalId} onChange={(event) => setGoalId(event.target.value)}>
              <option value="">Choose a goal</option>
              {goals.map((goal) => (
                <option key={goal.id} value={goal.id}>{goal.title}</option>
              ))}
            </Select>
          </Field>
        )}

        {kind === 'schedule' && (
          <Field label="Schedule" hint="Cron (0 9 * * 1), interval (15m, 2h) or an ISO time.">
            <Input value={schedule} onChange={(event) => setSchedule(event.target.value)} />
          </Field>
        )}
        {kind === 'watcher' && (
          <Field label="Folder" hint="New or changed files create a task. .git and node_modules are ignored.">
            <Input value={watchPath} onChange={(event) => setWatchPath(event.target.value)} />
          </Field>
        )}
        {kind === 'event' && (
          <Field label="Event type" hint="Use * to match any internal event.">
            <Input value={eventType} onChange={(event) => setEventType(event.target.value)} placeholder="agent.created" />
          </Field>
        )}
        {kind === 'webhook' && (
          <Field label="Webhook secret" hint="Optional. Requests must send X-PaliMind-Signature.">
            <Input value={secret} onChange={(event) => setSecret(event.target.value)} />
          </Field>
        )}

        <Field label="Task brief">
          <TextArea
            value={template}
            onChange={(event) => setTemplate(event.target.value)}
            rows={4}
            placeholder="What should the agent do when this fires?"
          />
        </Field>

        <div className="a2-form__row a2-form__row--three">
          <Field label="Quiet start">
            <Input value={quietStart} onChange={(event) => setQuietStart(event.target.value)} placeholder="22:00" />
          </Field>
          <Field label="Quiet end">
            <Input value={quietEnd} onChange={(event) => setQuietEnd(event.target.value)} placeholder="07:00" />
          </Field>
          <Field label="If missed">
            <Select value={missed} onChange={(event) => setMissed(event.target.value)}>
              <option value="skip">Skip</option>
              <option value="run">Run once</option>
              <option value="catch_up">Catch up once</option>
            </Select>
          </Field>
        </div>

        <div className="a2-trigger-flags">
          <label>
            <input type="checkbox" checked={autoRun} onChange={(event) => setAutoRun(event.target.checked)} />
            Run the task immediately when the agent is free
          </label>
          <label>
            <input type="checkbox" checked={highPriority} onChange={(event) => setHighPriority(event.target.checked)} />
            High priority (ignore quiet hours)
          </label>
        </div>

        {state.error && <div className="a2-form__error">{state.error}</div>}
      </div>
    </Dialog>
  );
}
