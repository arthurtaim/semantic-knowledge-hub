import { useParams } from "react-router-dom";
import { ProposalBatchPanel } from "../components/batches/ProposalBatchPanel";
import { PageToolbar } from "../components/shell/PageToolbar";

/** A proposal batch (docs/GITLAB_KNOWLEDGE_WORKFLOW.md §4b): its check, the one approval and the ONE GitLab MR. */
export function ProposalBatchPage() {
  const { id = "" } = useParams();
  return (
    <div className="proposal-batch-page">
      <PageToolbar crumbs={[{ label: "Предложения", to: "/proposals" }, { label: "Пакет на согласование" }]} />
      <ProposalBatchPanel batchId={id} />
    </div>
  );
}
