import { Dialog } from '../../ui/primitives';
import ResearchView from '../research/ResearchView';

/**
 * Chat-scoped research workspace. Deep Research already runs from the chat
 * composer; this dialog keeps its saved reports, findings and source library
 * one click away without adding a top-level app tab.
 */
export default function ChatResearchDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Research"
      subtitle="Reports, findings and sources saved from Deep Research."
      width={1080}
      className="research-dialog"
    >
      <ResearchView embedded onClose={onClose} />
    </Dialog>
  );
}
