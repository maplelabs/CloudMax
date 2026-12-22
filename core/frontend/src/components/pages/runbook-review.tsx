import { useEffect, useMemo, useState } from "react";
import { Check, GitCompareArrows, Loader2, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "../ui/button";
import { Card, CardContent } from "../ui/card";
import { Input } from "../ui/input";
import { Textarea } from "../ui/textarea";
import { useIncident } from "../../hooks/useIncidents";
import {
  useApproveRunbookProposal,
  useRejectRunbookProposal,
  useRunbookProposals,
} from "../../hooks/useRunbookProposals";
import type { RunbookProposal } from "../../types/runbooks";

export function RunbookReview() {
  const { data: proposals = [], isLoading, error } = useRunbookProposals();
  const approveProposal = useApproveRunbookProposal();
  const rejectProposal = useRejectRunbookProposal();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [isEditing, setIsEditing] = useState(false);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");

  const selected = useMemo(
    () => proposals.find((proposal) => proposal.id === selectedId) ?? proposals[0],
    [proposals, selectedId],
  );
  const {
    data: sourceIncident,
    isLoading: isSourceIncidentLoading,
    error: sourceIncidentError,
  } = useIncident(selected?.source_incident_id ?? null);

  useEffect(() => {
    if (!selected) return;
    setSelectedId(selected.id);
    setTitle(selected.proposed_title);
    setContent(selected.proposed_content);
    setRejectionReason("");
    setIsEditing(false);
  }, [selected?.id]);

  const handleApprove = async (proposal: RunbookProposal, edited = false) => {
    try {
      await approveProposal.mutateAsync({
        proposalId: proposal.id,
        ...(edited ? { title, content } : {}),
      });
      toast.success("Runbook proposal approved and versioned");
      setSelectedId(null);
      setIsEditing(false);
    } catch (approveError) {
      toast.error(
        approveError instanceof Error
          ? approveError.message
          : "Failed to approve runbook proposal",
      );
    }
  };

  const handleReject = async (proposal: RunbookProposal) => {
    try {
      await rejectProposal.mutateAsync({
        proposalId: proposal.id,
        rejectionReason: rejectionReason.trim() || undefined,
      });
      toast.success("Runbook proposal rejected");
      setSelectedId(null);
    } catch (rejectError) {
      toast.error(
        rejectError instanceof Error
          ? rejectError.message
          : "Failed to reject runbook proposal",
      );
    }
  };

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center gap-2">
        <Loader2 className="h-5 w-5 animate-spin" />
        Loading review queue...
      </div>
    );
  }

  if (error) {
    return (
      <div className="p-6 text-destructive">
        Failed to load runbook proposals: {error.message}
      </div>
    );
  }

  return (
    <div className="h-full overflow-auto bg-background p-6">
      <div className="mx-auto max-w-7xl space-y-4">
        <header>
          <h1 className="text-2xl font-semibold">Runbook review queue</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Review AI-generated runbooks and verification requests before they
            enter the approved library.
          </p>
        </header>

        {proposals.length === 0 ? (
          <Card>
            <CardContent className="py-12 text-center text-muted-foreground">
              No pending runbook proposals.
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
            <Card className="h-fit">
              <CardContent className="space-y-2 p-3">
                {proposals.map((proposal) => (
                  <button
                    key={proposal.id}
                    type="button"
                    onClick={() => setSelectedId(proposal.id)}
                    className={`w-full rounded-md border p-3 text-left transition-colors ${
                      selected?.id === proposal.id
                        ? "border-primary bg-primary/5"
                        : "border-border hover:bg-muted/50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">
                        {proposal.proposed_title}
                      </span>
                      <span className="shrink-0 rounded bg-muted px-2 py-0.5 text-xs">
                        {proposal.proposal_type}
                      </span>
                    </div>
                    <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">
                      {proposal.incident_title || proposal.review_reason || proposal.problem_summary}
                    </p>
                    <p className="mt-2 text-xs text-muted-foreground">
                      {new Date(proposal.created_at).toLocaleString()}
                    </p>
                  </button>
                ))}
              </CardContent>
            </Card>

            {selected && (
              <Card>
                <CardContent className="space-y-4 p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <GitCompareArrows className="h-5 w-5 text-muted-foreground" />
                        <h2 className="text-xl font-semibold">
                          {selected.proposed_title}
                        </h2>
                      </div>
                      <p className="mt-1 text-sm text-muted-foreground">
                        {selected.incident_title
                          ? `Source incident: ${selected.incident_title}`
                          : selected.review_reason || selected.problem_summary}
                      </p>
                    </div>
                    {selected.similarity_score !== null && (
                      <span className="rounded-full bg-muted px-3 py-1 text-sm">
                        {Math.round(selected.similarity_score * 100)}% similar
                      </span>
                    )}
                  </div>

                  {selected.change_summary && (
                    <p className="text-sm">{selected.change_summary}</p>
                  )}

                  {selected.source_incident_id !== null && (
                    <section className="rounded-md border p-4">
                      <h3 className="font-medium">Source incident</h3>
                      {isSourceIncidentLoading && (
                        <p className="mt-2 text-sm text-muted-foreground">
                          Loading incident details...
                        </p>
                      )}
                      {sourceIncidentError && (
                        <p className="mt-2 text-sm text-destructive">
                          Failed to load the source incident: {sourceIncidentError.message}
                        </p>
                      )}
                      {sourceIncident && (
                        <div className="mt-2 space-y-3">
                          <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
                            <span>{sourceIncident.service_name}</span>
                            <span>Status: {sourceIncident.status}</span>
                            <span>
                              RCA: {sourceIncident.rca.confidence_level || "Unavailable"} confidence
                            </span>
                          </div>
                          <p className="text-sm">
                            {sourceIncident.rca.root_cause_summary || "No RCA summary available."}
                          </p>
                          {sourceIncident.rca.evidence_collected.length > 0 && (
                            <ul className="list-disc space-y-1 pl-5 text-sm">
                              {sourceIncident.rca.evidence_collected.map((item, index) => (
                                <li key={`${index}-${item}`}>{item}</li>
                              ))}
                            </ul>
                          )}
                          {sourceIncident.timeline.length > 0 && (
                            <details>
                              <summary className="cursor-pointer text-sm font-medium">
                                Incident timeline
                              </summary>
                              <ol className="mt-2 space-y-2 border-l pl-4 text-sm">
                                {sourceIncident.timeline.map((event) => (
                                  <li key={event.id}>
                                    <span className="font-medium">{event.event_type}</span>
                                    <span className="ml-2 text-xs text-muted-foreground">
                                      {new Date(event.occurred_at).toLocaleString()}
                                    </span>
                                    <p className="text-muted-foreground">{event.description}</p>
                                  </li>
                                ))}
                              </ol>
                            </details>
                          )}
                          {sourceIncident.error_logs && (
                            <details>
                              <summary className="cursor-pointer text-sm font-medium">
                                Error logs
                              </summary>
                              <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 text-xs">
                                {sourceIncident.error_logs}
                              </pre>
                            </details>
                          )}
                        </div>
                      )}
                    </section>
                  )}

                  {isEditing ? (
                    <div className="space-y-3">
                      <Input
                        value={title}
                        onChange={(event) => setTitle(event.target.value)}
                        aria-label="Runbook title"
                      />
                      <Textarea
                        value={content}
                        onChange={(event) => setContent(event.target.value)}
                        className="min-h-[28rem] font-mono text-sm"
                        aria-label="Edit proposed runbook"
                      />
                    </div>
                  ) : selected.previous_content ? (
                    <div className="grid gap-3 xl:grid-cols-2">
                      <section>
                        <h3 className="mb-2 font-medium">Current runbook</h3>
                        <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap rounded-md border bg-muted/30 p-4 text-xs">
                          {selected.previous_content}
                        </pre>
                      </section>
                      <section>
                        <h3 className="mb-2 font-medium">Proposed version</h3>
                        <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap rounded-md border bg-muted/30 p-4 text-xs">
                          {selected.proposed_content}
                        </pre>
                      </section>
                    </div>
                  ) : (
                    <section>
                      <h3 className="mb-2 font-medium">New runbook draft</h3>
                      <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap rounded-md border bg-muted/30 p-4 text-xs">
                        {selected.proposed_content}
                      </pre>
                    </section>
                  )}

                  {!isEditing && selected.content_diff && (
                    <details>
                      <summary className="cursor-pointer text-sm font-medium">
                        View generated diff
                      </summary>
                      <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded-md border bg-muted/30 p-4 text-xs">
                        {selected.content_diff}
                      </pre>
                    </details>
                  )}

                  <div className="space-y-2 border-t pt-4">
                    <Textarea
                      value={rejectionReason}
                      onChange={(event) => setRejectionReason(event.target.value)}
                      placeholder="Optional reason for rejection"
                      aria-label="Rejection reason"
                    />
                    <div className="flex flex-wrap justify-end gap-2">
                      {isEditing ? (
                        <>
                          <Button
                            variant="outline"
                            onClick={() => {
                              setIsEditing(false);
                              setTitle(selected.proposed_title);
                              setContent(selected.proposed_content);
                            }}
                          >
                            Cancel edit
                          </Button>
                          <Button
                            disabled={approveProposal.isPending}
                            onClick={() => void handleApprove(selected, true)}
                          >
                            {approveProposal.isPending ? (
                              <Loader2 className="animate-spin" />
                            ) : (
                              <Check />
                            )}
                            Approve edited runbook
                          </Button>
                        </>
                      ) : (
                        <>
                          <Button
                            variant="destructive"
                            disabled={rejectProposal.isPending}
                            onClick={() => void handleReject(selected)}
                          >
                            {rejectProposal.isPending ? <Loader2 className="animate-spin" /> : <X />}
                            Reject
                          </Button>
                          <Button
                            variant="outline"
                            onClick={() => setIsEditing(true)}
                          >
                            Edit &amp; Approve
                          </Button>
                          <Button
                            disabled={approveProposal.isPending}
                            onClick={() => void handleApprove(selected)}
                          >
                            {approveProposal.isPending ? (
                              <Loader2 className="animate-spin" />
                            ) : (
                              <Check />
                            )}
                            Approve
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                </CardContent>
              </Card>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
