import { useState } from 'react';
import { Button, Dialog, Field, Input, Select, TextArea } from '../../../../ui/primitives';
import { createGroup, openGroup, closeNewGroup, useAgentsV2 } from '../store/agentsStore';

export default function NewGroupDialog() {
  const state = useAgentsV2();
  const [name, setName] = useState('');
  const [purpose, setPurpose] = useState('');
  const [kind, setKind] = useState('team');
  const [members, setMembers] = useState<string[]>([]);
  const [lead, setLead] = useState('');
  const [busy, setBusy] = useState(false);

  const toggle = (agentId: string) => {
    setMembers((current) =>
      current.includes(agentId)
        ? current.filter((item) => item !== agentId)
        : [...current, agentId],
    );
    if (!lead) setLead(agentId);
  };

  const submit = async () => {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const group = await createGroup({
        kind,
        name: name.trim(),
        purpose: purpose.trim(),
        lead_agent_id: lead || members[0] || '',
        members,
      });
      closeNewGroup();
      if (group) await openGroup(group.id);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={state.newGroupOpen}
      onClose={closeNewGroup}
      title="New group"
      subtitle="Teams and channels share one work timeline."
      width={560}
      footer={
        <>
          <Button variant="ghost" onClick={closeNewGroup}>Cancel</Button>
          <Button variant="primary" onClick={() => void submit()} disabled={!name.trim() || busy}>
            {busy ? 'Creating…' : 'Create group'}
          </Button>
        </>
      }
    >
      <div className="a2-form">
        <div className="a2-form__row">
          <Field label="Name">
            <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="Launch team" />
          </Field>
          <Field label="Kind">
            <Select value={kind} onChange={(event) => setKind(event.target.value)}>
              <option value="team">Team</option>
              <option value="channel">Channel</option>
            </Select>
          </Field>
        </div>
        <Field label="Purpose">
          <TextArea value={purpose} onChange={(event) => setPurpose(event.target.value)} rows={2} placeholder="Ship the launch brief" />
        </Field>
        <Field label="Members" hint="The lead is chosen from the selected members.">
          <div className="a2-group__members">
            {state.agents.map((agent) => (
              <label key={agent.id} className="a2-trigger-flags">
                <input
                  type="checkbox"
                  checked={members.includes(agent.id)}
                  onChange={() => toggle(agent.id)}
                />
                {agent.display_name || agent.name}
              </label>
            ))}
          </div>
        </Field>
        {members.length > 0 && (
          <Field label="Lead">
            <Select value={lead} onChange={(event) => setLead(event.target.value)}>
              {members.map((agentId) => {
                const agent = state.agents.find((item) => item.id === agentId);
                return (
                  <option key={agentId} value={agentId}>
                    {agent?.display_name || agent?.name || agentId}
                  </option>
                );
              })}
            </Select>
          </Field>
        )}
        {state.error && <div className="a2-form__error">{state.error}</div>}
      </div>
    </Dialog>
  );
}
