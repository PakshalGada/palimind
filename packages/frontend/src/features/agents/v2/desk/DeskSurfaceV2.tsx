import { useEffect, useState } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button } from '../../../../ui/primitives';
import {
  captureDeskFrame,
  deskRelease,
  deskStop,
  deskTakeover,
  refreshDesk,
  useAgentsV2,
} from '../store/agentsStore';
import TeachDialog from './TeachDialog';

export default function DeskSurfaceV2({ agentId }: { agentId: string }) {
  const state = useAgentsV2();
  const desk = state.desk[agentId];
  const frame = state.deskFrames[agentId];
  const [teachOpen, setTeachOpen] = useState(false);

  useEffect(() => {
    void refreshDesk(agentId);
  }, [agentId]);

  const takeover = desk?.state.takeover === 'user';

  return (
    <div className="a2-desk">
      <header className="a2-work__head">
        <div>
          <p className="a2-eyebrow">Desk</p>
          <h1 className="a2-title">Your machine, supervised</h1>
          <p className="a2-subtitle">
            The live desktop and browser frame, the action log, and takeover when an agent
            needs you.
          </p>
        </div>
        <div className="a2-work__head-actions">
          <Button size="sm" onClick={() => void captureDeskFrame(agentId)}>
            <AppIcon name="camera" size={13} />
            Capture frame
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setTeachOpen(true)}>
            <AppIcon name="bolt" size={13} />
            Teach
          </Button>
        </div>
      </header>

      <div className="a2-desk__state">
        <span className={`a2-desk__dot${takeover ? ' is-user' : ''}`} aria-hidden="true" />
        <span>
          {desk?.state.state || 'idle'} ·{' '}
          {takeover ? 'you have control' : 'agent has control'}
        </span>
        <span className="a2-mono">{desk?.desktop.enabled ? 'computer use on' : 'computer use off'}</span>
        <span className="a2-mono">{desk?.browser.name || 'shared profile'}</span>
      </div>

      <div className="a2-desk__actions">
        {takeover ? (
          <Button size="sm" variant="primary" onClick={() => void deskRelease(agentId)}>
            Release to agent
          </Button>
        ) : (
          <Button size="sm" onClick={() => void deskTakeover(agentId)}>
            <AppIcon name="user" size={13} />
            Take over
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => void deskStop(agentId)}>
          <AppIcon name="stop" size={13} />
          Stop desk
        </Button>
      </div>

      <div className="a2-desk__grid">
        <section className="a2-desk__frame" aria-label="Live frame">
          <div className="a2-panel__head">
            <h2 className="a2-panel__title">Live frame</h2>
            <span className="a2-mono">{frame?.path ? frame.path.split('/').pop() : 'on demand'}</span>
          </div>
          {frame?.available && frame.image ? (
            <img className="a2-desk__image" src={frame.image} alt="Current desktop frame" />
          ) : (
            <div className="a2-desk__placeholder">
              <p className="a2-section__empty">
                {frame?.error || 'No frame captured yet. Capture frame reads the local screen only.'}
              </p>
              <Button size="sm" onClick={() => void captureDeskFrame(agentId)}>Capture frame</Button>
            </div>
          )}
        </section>

        <aside className="a2-desk__side">
          <section>
            <div className="a2-panel__head">
              <h2 className="a2-panel__title">Action log</h2>
              <span className="a2-section__count">{desk?.actions.length || 0}</span>
            </div>
            {desk?.actions.length ? (
              <ul className="a2-desk__log">
                {[...desk.actions].reverse().slice(0, 12).map((action) => (
                  <li key={action.id} className="a2-desk__logrow">
                    <span className="a2-mono">{action.created_at.slice(11, 16)}</span>
                    <span className="a2-desk__kind">{action.kind}</span>
                    <span>{action.action}</span>
                    <span className="a2-desk__target">{action.target}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="a2-section__empty">Browser and desktop actions will appear here.</p>
            )}
          </section>

          <section>
            <div className="a2-panel__head">
              <h2 className="a2-panel__title">Open files</h2>
              <span className="a2-section__count">{desk?.open_files.length || 0}</span>
            </div>
            {desk?.open_files.length ? (
              <ul className="a2-list">
                {desk.open_files.slice(0, 8).map((file) => (
                  <li key={file.path} className="a2-list__item">
                    <span>{file.name}</span>
                    <span className="a2-mono">{Math.max(1, Math.round(file.size / 1024))} KB</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="a2-section__empty">No workspace files yet.</p>
            )}
          </section>

          <section>
            <div className="a2-panel__head">
              <h2 className="a2-panel__title">Artifacts</h2>
              <span className="a2-section__count">{desk?.artifacts.length || 0}</span>
            </div>
            {desk?.artifacts.length ? (
              <ul className="a2-list">
                {desk.artifacts.slice(0, 8).map((artifact, index) => (
                  <li key={String(artifact.id || index)} className="a2-list__item">
                    <span>{String(artifact.title || artifact.name || 'Artifact')}</span>
                    <span className="a2-mono">{String(artifact.type || 'file')}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="a2-section__empty">Artifacts produced by runs appear here.</p>
            )}
          </section>
        </aside>
      </div>

      <TeachDialog open={teachOpen} agentId={agentId} onClose={() => setTeachOpen(false)} />
    </div>
  );
}
