import { useEffect, useState } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button, EmptyState, Input, Select, TextArea } from '../../../../ui/primitives';
import { StatusPill } from '../components/StatusPill';
import {
  addGroupMember,
  assignGroupTask,
  createGroupTask,
  loadGroup,
  openIndex,
  postGroupMessage,
  refreshGroups,
  removeGroupMember,
  useAgentsV2,
} from '../store/agentsStore';

export default function GroupViewV2({ groupId }: { groupId: string }) {
  const state = useAgentsV2();
  const group = state.group[groupId];
  const timeline = state.groupTimeline[groupId] || [];
  const tasks = state.groupTasks[groupId] || [];
  const [message, setMessage] = useState('');
  const [taskTitle, setTaskTitle] = useState('');
  const [taskOwner, setTaskOwner] = useState('');
  const [memberToAdd, setMemberToAdd] = useState('');

  useEffect(() => {
    void refreshGroups();
    void loadGroup(groupId);
  }, [groupId]);

  useEffect(() => {
    if (group && !taskOwner) setTaskOwner(group.lead_agent_id || group.members[0]?.agent_id || '');
  }, [group, taskOwner]);

  if (!group) {
    return (
      <div className="a2-work">
        <Button size="sm" variant="ghost" onClick={openIndex}>Back</Button>
        <p className="a2-section__empty">Loading group…</p>
      </div>
    );
  }

  const available = state.agents.filter(
    (agent) => !group.members.some((member) => member.agent_id === agent.id),
  );

  const send = async () => {
    if (!message.trim()) return;
    await postGroupMessage(groupId, message.trim());
    setMessage('');
  };

  const createTask = async () => {
    if (!taskTitle.trim() || !taskOwner) return;
    await createGroupTask(groupId, {
      title: taskTitle.trim(),
      agent_id: taskOwner,
    });
    setTaskTitle('');
  };

  return (
    <div className="a2-group">
      <header className="a2-work__head">
        <div>
          <button type="button" className="a2-link" onClick={openIndex}>
            <AppIcon name="arrow-left" size={12} /> All groups
          </button>
          <p className="a2-eyebrow">{group.kind}</p>
          <h1 className="a2-title">{group.name}</h1>
          <p className="a2-subtitle">{group.purpose || 'A shared group for work and handoffs.'}</p>
        </div>
        <div className="a2-group__meta">
          <span className="a2-mono">lead · {group.lead?.display_name || group.lead?.name || '—'}</span>
          <span className="a2-mono">{group.members.length} members</span>
        </div>
      </header>

      <div className="a2-group__body">
        <section className="a2-group__timeline">
          <div className="a2-panel__head">
            <h2 className="a2-panel__title">Shared timeline</h2>
            <span className="a2-section__count">{timeline.length}</span>
          </div>
          {timeline.length === 0 ? (
            <EmptyState compact title="No activity yet" description="Messages and task ownership changes share one timeline." />
          ) : (
            <ul className="a2-timeline">
              {timeline.map((item) => (
                <li key={`${item.kind}-${item.id}`} className={`a2-group__item a2-group__item--${item.kind}`}>
                  <span className="a2-timeline__time">{item.at.slice(11, 16)}</span>
                  {item.kind === 'message' ? (
                    <>
                      <span className="a2-mono">{item.author?.display_name || item.author?.name || 'You'}</span>
                      <span className="a2-group__text">{item.text}</span>
                    </>
                  ) : (
                    <>
                      <StatusPill status={item.status || 'queued'} />
                      <span className="a2-group__text">{item.text}</span>
                      <span className="a2-mono">{item.owner?.display_name || item.owner?.name || ''}</span>
                    </>
                  )}
                </li>
              ))}
            </ul>
          )}
          <div className="a2-group__composer">
            <TextArea
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              rows={2}
              placeholder="Message the group…"
              aria-label="Group message"
            />
            <Button size="sm" variant="primary" disabled={!message.trim()} onClick={() => void send()}>
              <AppIcon name="send" size={13} />
              Send
            </Button>
          </div>
        </section>

        <aside className="a2-group__side">
          <section>
            <div className="a2-panel__head">
              <h2 className="a2-panel__title">Members</h2>
              <span className="a2-section__count">{group.members.length}</span>
            </div>
            <ul className="a2-list">
              {group.members.map((member) => (
                <li key={member.agent_id} className="a2-list__item">
                  <span>{member.agent?.display_name || member.agent?.name || member.agent_id}</span>
                  <span className="a2-mono">{member.role}</span>
                  {member.agent_id !== group.lead_agent_id && (
                    <button
                      type="button"
                      className="a2-link"
                      onClick={() => void removeGroupMember(groupId, member.agent_id)}
                    >
                      Remove
                    </button>
                  )}
                </li>
              ))}
            </ul>
            {available.length > 0 && (
              <div className="a2-group__add">
                <Select value={memberToAdd} onChange={(event) => setMemberToAdd(event.target.value)}>
                  <option value="">Add a member…</option>
                  {available.map((agent) => (
                    <option key={agent.id} value={agent.id}>{agent.display_name || agent.name}</option>
                  ))}
                </Select>
                <Button
                  size="sm"
                  disabled={!memberToAdd}
                  onClick={() => {
                    if (memberToAdd) void addGroupMember(groupId, memberToAdd);
                    setMemberToAdd('');
                  }}
                >
                  Add
                </Button>
              </div>
            )}
          </section>

          <section>
            <div className="a2-panel__head">
              <h2 className="a2-panel__title">Tasks</h2>
              <span className="a2-section__count">{tasks.length}</span>
            </div>
            <div className="a2-group__newtask">
              <Input
                value={taskTitle}
                onChange={(event) => setTaskTitle(event.target.value)}
                placeholder="New task title"
              />
              <Select value={taskOwner} onChange={(event) => setTaskOwner(event.target.value)}>
                {group.members.map((member) => (
                  <option key={member.agent_id} value={member.agent_id}>
                    {member.agent?.display_name || member.agent?.name || member.agent_id}
                  </option>
                ))}
              </Select>
              <Button size="sm" variant="primary" disabled={!taskTitle.trim() || !taskOwner} onClick={() => void createTask()}>
                Create
              </Button>
            </div>
            {tasks.length === 0 ? (
              <p className="a2-section__empty">No group tasks yet.</p>
            ) : (
              <ul className="a2-list">
                {tasks.map((task) => (
                  <li key={task.id} className="a2-group__task">
                    <StatusPill status={task.status} />
                    <span className="a2-group__text">{task.title}</span>
                    <Select
                      value={task.agent_id}
                      onChange={(event) => void assignGroupTask(groupId, task.id, event.target.value)}
                    >
                      {group.members.map((member) => (
                        <option key={member.agent_id} value={member.agent_id}>
                          {member.agent?.display_name || member.agent?.name || member.agent_id}
                        </option>
                      ))}
                    </Select>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
    </div>
  );
}
