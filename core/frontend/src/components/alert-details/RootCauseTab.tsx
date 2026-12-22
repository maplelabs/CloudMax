import { useState } from "react";
import { RefreshCw, Clock, Link2, FilePlus2, CheckCircle2 } from "lucide-react";
import { toast } from "sonner";
import { Card, CardContent } from "../ui/card";
import { Button } from "../ui/button";
import { RootCauseContent } from "./RootCauseContent";
import { ResolveIncidentDialog } from "./ResolveIncidentDialog";
import {
  linkRunbookToIncident,
  useIncidentForAlert,
  useRequestRunbookProposal,
  useResolveIncident,
} from "../../hooks/useIncidents";

interface RootCauseTabProps {
  alert: any;
  rootCause: any;
  rootCauseLoading: boolean;
  handleManualTriage: () => void;
}

export const RootCauseTab = ({ alert, rootCause, rootCauseLoading, handleManualTriage }: RootCauseTabProps) => {
  const alertId = alert?.id == null ? "" : String(alert.id);
  const { data: incident } = useIncidentForAlert(alertId);
  const requestRunbookProposal = useRequestRunbookProposal();
  const resolveIncident = useResolveIncident();
  const [resolveDialogOpen, setResolveDialogOpen] = useState(false);

  return (
    <div className="pb-6">
      <Card className="box-shadow rounded-lg mr-2">
        {/* <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="title">Alert Investigation Summary</CardTitle>
        </CardHeader> */}
        <CardContent className="px-6">
          {rootCauseLoading ? (
            <div className="text-center py-16">
              <RefreshCw className="h-8 w-8 animate-spin mx-auto mb-4 text-muted" />
              <p className="text-secondary">Loading root cause analysis...</p>
            </div>
          ) : (alert.triage_status === "success" || alert.triage_status === "error") && rootCause ? (
            <RootCauseContent content={rootCause.content} />
          ) : (alert.triage_status === "pending") ? (
            <div className="text-center py-16">
              <div className="max-w-md mx-auto">
                <div className="mb-4">
                  <div className="mx-auto w-12 h-12 bg-surface-secondary rounded-full flex items-center justify-center">
                    <Clock className="h-6 w-6 text-muted" />
                  </div>
                </div>
                <h3 className="text-lg font-medium text-foreground mb-2">Analysis In Pending</h3>
                <p className="text-secondary">
                  <button type="button" onClick={handleManualTriage} className="text-info cursor-pointer underline hover:text-info-dark">Click here</button> or start triage to generate a root cause analysis.
                </p>
              </div>
            </div>
          ) : (
            <div className="text-center py-16">
              <div className="max-w-md mx-auto">
                <div className="mb-4">
                  <div className="mx-auto w-12 h-12 bg-surface-secondary rounded-full flex items-center justify-center">
                    <Clock className="h-6 w-6 text-muted" />
                  </div>
                </div>
                <h3 className="text-lg font-medium text-foreground mb-2">Analysis In Progress</h3>
                <p className="text-secondary">
                  Root cause analysis will be available once triage is completed successfully. Please check back later.
                </p>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
      {incident && (
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <Card className="box-shadow rounded-lg">
            <CardContent className="space-y-3 p-6">
              <div className="flex items-start justify-between gap-3">
                <h3 className="font-semibold">Incident intelligence</h3>
                {incident.rca.confidence_level && (
                  <span className="rounded-full bg-muted px-3 py-1 text-xs">
                    {incident.rca.confidence_level} confidence
                  </span>
                )}
              </div>
              <p className="text-sm">{incident.rca.root_cause_summary}</p>
              {incident.rca.evidence_collected.length > 0 && (
                <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                  {incident.rca.evidence_collected.map((item, index) => (
                    <li key={`${index}-${item}`}>{item}</li>
                  ))}
                </ul>
              )}
              <div className="flex flex-wrap items-center gap-2">
                {incident.rca.root_cause_summary && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={requestRunbookProposal.isPending}
                    onClick={async () => {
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
                    }}
                  >
                    <FilePlus2 className="mr-2 h-4 w-4" />
                    Generate runbook proposal
                  </Button>
                )}
                {incident.rca.root_cause_summary && incident.rca.confidence_level && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={incident.status === "resolved" || resolveIncident.isPending}
                    onClick={() => setResolveDialogOpen(true)}
                  >
                    <CheckCircle2 className="mr-2 h-4 w-4" />
                    {incident.status === "resolved" ? "Resolved" : "Mark as resolved"}
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>
          <ResolveIncidentDialog
            open={resolveDialogOpen}
            onOpenChange={setResolveDialogOpen}
            isResolving={resolveIncident.isPending}
            onConfirm={async () => {
              try {
                await resolveIncident.mutateAsync(incident.id);
                toast.success("Incident marked as resolved");
                setResolveDialogOpen(false);
              } catch (resolveError) {
                toast.error(
                  resolveError instanceof Error
                    ? resolveError.message
                    : "Failed to resolve incident",
                );
              }
            }}
          />

          <Card className="box-shadow rounded-lg">
            <CardContent className="space-y-4 p-6">
              <section>
                <h3 className="font-semibold">Similar past incidents</h3>
                {incident.similar_incidents.length === 0 ? (
                  <p className="mt-2 text-sm text-muted-foreground">
                    No similar incidents with successful triage and a valid RCA matched this alert.
                  </p>
                ) : (
                  <div className="mt-2 space-y-3">
                    {incident.similar_incidents.map((match) => (
                      <article key={match.id} className="border-b pb-3 last:border-0">
                        <div className="flex justify-between gap-2 text-sm">
                          <span className="font-medium">{match.title}</span>
                          <span className="text-muted-foreground">
                            {Math.round(match.similarity_score * 100)}%
                          </span>
                        </div>
                        {match.root_cause_summary && (
                          <p className="mt-1 text-sm">{match.root_cause_summary}</p>
                        )}
                        {match.resolution_steps.length > 0 && (
                          <ul className="mt-1 list-disc pl-5 text-xs text-muted-foreground">
                            {match.resolution_steps.map((step, index) => (
                              <li key={`${match.id}-${index}`}>{step}</li>
                            ))}
                          </ul>
                        )}
                      </article>
                    ))}
                  </div>
                )}
              </section>
              <section>
                <h3 className="font-semibold">Similar approved runbooks</h3>
                {incident.similar_runbooks.map((runbook) => (
                  <div key={runbook.id} className="mt-2 flex items-center justify-between gap-2">
                    <span className="text-sm">{runbook.title}</span>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={async () => {
                        try {
                          await linkRunbookToIncident(incident.id, runbook.id);
                          toast.success("Runbook linked to incident");
                        } catch (linkError) {
                          toast.error(
                            linkError instanceof Error
                              ? linkError.message
                              : "Failed to link runbook",
                          );
                        }
                      }}
                    >
                      <Link2 className="mr-2 h-4 w-4" />
                      Link
                    </Button>
                  </div>
                ))}
                {incident.similar_runbooks.length === 0 && (
                  <p className="mt-2 text-sm text-muted-foreground">
                    No approved runbooks matched this alert.
                  </p>
                )}
              </section>
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
};
