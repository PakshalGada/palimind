import { useEffect } from 'react';
import { AppIcon } from '../../../../ui/AppIcon';
import { Button, EmptyState } from '../../../../ui/primitives';
import { refreshDesk, useAgentsV2 } from '../store/agentsStore';

export default function FilesSurfaceV2({ agentId }: { agentId: string }) {
  const state = useAgentsV2();
  const desk = state.desk[agentId];

  useEffect(() => {
    void refreshDesk(agentId);
  }, [agentId]);

  const files = desk?.workspace.files || [];
  const artifacts = desk?.workspace.artifacts || [];

  return (
    <div className="a2-work">
      <header className="a2-work__head">
        <div>
          <p className="a2-eyebrow">Files</p>
          <h1 className="a2-title">Agent workspace</h1>
          <p className="a2-subtitle">
            Files the agent can read and write, plus artifacts produced by its runs.
          </p>
        </div>
        <Button size="sm" variant="ghost" onClick={() => void refreshDesk(agentId)}>
          <AppIcon name="refresh" size={13} />
          Refresh
        </Button>
      </header>

      <p className="a2-mono a2-work__root">{desk?.workspace.root || 'Loading workspace…'}</p>

      <div className="a2-columns">
        <section className="a2-section">
          <div className="a2-section__head">
            <h2 className="a2-section__title">Files</h2>
            <span className="a2-section__count">{files.length}</span>
          </div>
          {files.length === 0 ? (
            <EmptyState
              compact
              title="No files yet"
              description="Files the agent writes to its workspace will appear here."
            />
          ) : (
            <ul className="a2-list">
              {files.map((file) => (
                <li key={file.path} className="a2-list__item">
                  <span>{file.name}</span>
                  <span className="a2-mono">{file.path}</span>
                  <span className="a2-mono">{Math.max(1, Math.round(file.size / 1024))} KB</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="a2-section">
          <div className="a2-section__head">
            <h2 className="a2-section__title">Artifacts</h2>
            <span className="a2-section__count">{artifacts.length}</span>
          </div>
          {artifacts.length === 0 ? (
            <EmptyState
              compact
              title="No artifacts yet"
              description="Artifacts saved by run tools will appear here."
            />
          ) : (
            <ul className="a2-list">
              {artifacts.map((artifact, index) => (
                <li key={String(artifact.id || index)} className="a2-list__item">
                  <span>{String(artifact.title || artifact.name || 'Artifact')}</span>
                  <span className="a2-mono">{String(artifact.type || 'file')}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
