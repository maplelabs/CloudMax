import { useState } from "react";
import { FilePlus2, Link2, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { Card, CardContent } from "../ui/card";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "../ui/dialog";
import { ScrollArea } from "../ui/scroll-area";
import { MarkdownContent } from "../alert-details/MarkdownContent";
import {
  IncidentDetails,
  SimilarRunbook,
  linkRunbookToIncident,
  useRequestRunbookProposal,
} from "../../hooks/useIncidents";

interface RunbookIntelligenceSectionProps {
  incident: IncidentDetails;
}

/**
 * Shared "Runbook Intelligence" block (RCA summary + generate-proposal action,
 * similar past incidents, and similar approved runbooks) used by both the
 * single-alert and alert-group remediation tabs so the two views stay
 * consistent instead of drifting into two different implementations.
 */
export function RunbookIntelligenceSection({ incident }: RunbookIntelligenceSectionProps) {
  const requestRunbookProposal = useRequestRunbookProposal();
  const [previewRunbook, setPreviewRunbook] = useState<SimilarRunbook | null>(null);

  const handleGenerateProposal = async () => {
    try {
      const proposal = await requestRunbookProposal.mutateAsync(incident.id);
      toast.success(
        `${proposal.proposal_type === "UPDATE" ? "Update" : "New"} runbook proposal sent for review`,
      );
    } catch (proposalError) {
      toast.error(
        proposalError instanceof Error
          ? proposalError.message
          : "Failed to request runbook proposal",
      );
    }
  };

  const handleLinkRunbook = async (runbookId: number) => {
    try {
      await linkRunbookToIncident(incident.id, runbookId);
      toast.success("Runbook linked to incident");
    } catch (linkError) {
      toast.error(
        linkError instanceof Error ? linkError.message : "Failed to link runbook",
      );
    }
  };

  return (
    <div className="mt-4 grid gap-4 lg:grid-cols-2">
      <Card className="box-shadow rounded-lg mr-2">
        <CardContent className="p-6 space-y-3">
          <h3 className="text-lg font-semibold">Runbook Intelligence</h3>
          <p className="text-sm text-muted-foreground">
            {incident.rca.root_cause_summary || "RCA is not available yet."}
          </p>
          {incident.rca.evidence_collected.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
              {incident.rca.evidence_collected.map((item, index) => (
                <li key={`${index}-${item}`}>{item}</li>
              ))}
            </ul>
          )}
          {incident.rca.root_cause_summary && (
            <Button
              size="sm"
              variant="outline"
              disabled={requestRunbookProposal.isPending}
              onClick={handleGenerateProposal}
            >
              {requestRunbookProposal.isPending ? (
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              ) : (
                <FilePlus2 className="mr-2 h-4 w-4" />
              )}
              Generate runbook proposal
            </Button>
          )}
        </CardContent>
      </Card>

      <Card className="box-shadow rounded-lg mr-2">
        <CardContent className="p-6">
          <h3 className="text-lg font-semibold">Similar past incidents</h3>
          {incident.similar_incidents.length === 0 ? (
            <p className="mt-3 text-sm text-muted-foreground">
              No similar incidents with successful triage and a valid RCA matched this alert.
            </p>
          ) : (
            <div className="mt-3 space-y-4">
              {incident.similar_incidents.map((match) => (
                <article key={match.id} className="border-b pb-3 last:border-0">
                  <div className="flex justify-between gap-2">
                    <h4 className="font-medium">{match.title}</h4>
                    <span className="text-xs text-muted-foreground">
                      {Math.round(match.similarity_score * 100)}%
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">{match.service_name}</p>
                  {match.root_cause_summary && (
                    <p className="mt-2 text-sm">{match.root_cause_summary}</p>
                  )}
                  {match.resolution_steps.length > 0 && (
                    <ol className="mt-2 list-decimal pl-5 text-sm">
                      {match.resolution_steps.map((step, index) => (
                        <li key={`${match.id}-${index}`}>{step}</li>
                      ))}
                    </ol>
                  )}
                </article>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Card className="box-shadow rounded-lg mr-2 lg:col-span-2">
        <CardContent className="p-6">
          <h3 className="text-lg font-semibold">Similar approved runbooks</h3>
          {incident.similar_runbooks.length === 0 ? (
            <p className="mt-3 text-sm text-muted-foreground">
              No approved runbooks matched this incident.
            </p>
          ) : (
            <div className="mt-3 space-y-4">
              {incident.similar_runbooks.map((runbook) => (
                <article key={runbook.id} className="border-b pb-3 last:border-0">
                  <div className="flex items-center justify-between gap-2">
                    <h4 className="font-medium">{runbook.title}</h4>
                    <span className="text-xs text-muted-foreground">
                      {Math.round(runbook.similarity_score * 100)}%
                    </span>
                  </div>
                  <div className="relative mt-2 max-h-28 overflow-hidden">
                    <MarkdownContent content={runbook.content} />
                    <div className="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-background to-transparent" />
                  </div>
                  <div className="mt-2 flex gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setPreviewRunbook(runbook)}
                    >
                      View full runbook
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => handleLinkRunbook(runbook.id)}
                    >
                      <Link2 className="mr-2 h-4 w-4" />
                      Link runbook
                    </Button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={previewRunbook !== null} onOpenChange={(open) => !open && setPreviewRunbook(null)}>
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle>{previewRunbook?.title}</DialogTitle>
          </DialogHeader>
          <ScrollArea className="max-h-[70vh] pr-4">
            <MarkdownContent content={previewRunbook?.content} />
          </ScrollArea>
        </DialogContent>
      </Dialog>
    </div>
  );
}
