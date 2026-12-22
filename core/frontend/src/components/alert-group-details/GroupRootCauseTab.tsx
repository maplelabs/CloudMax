import { useState } from "react";
import { Card, CardContent } from "../ui/card";
import { AlertCircle, Loader2, Link2, FilePlus2, CheckCircle2 } from "lucide-react";
import { Button } from "../ui/button";
import { toast } from "sonner";
import { RootCauseContent } from "../alert-details/RootCauseContent";
import { ResolveIncidentDialog } from "../alert-details/ResolveIncidentDialog";
import {
  linkRunbookToIncident,
  useIncidentForAlertGroup,
  useRequestRunbookProposal,
  useResolveIncident,
} from "../../hooks/useIncidents";

interface GroupRootCauseTabProps {
  groupId: string;
  rootCause?: {
    content: string;
  } | null;
}

export function GroupRootCauseTab({ groupId, rootCause }: GroupRootCauseTabProps) {
  const { data: incident, isLoading, error } = useIncidentForAlertGroup(groupId);
  const requestRunbookProposal = useRequestRunbookProposal();
  const resolveIncident = useResolveIncident();
  const [resolveDialogOpen, setResolveDialogOpen] = useState(false);

  if (!rootCause && !incident && isLoading) {
    return (
      <Card className="box-shadow rounded-lg mr-2">
        <CardContent className="flex items-center justify-center gap-2 py-12">
          <Loader2 className="h-5 w-5 animate-spin" />
          Loading incident intelligence...
        </CardContent>
      </Card>
    );
  }

  if (!rootCause && !incident && !error) {
    return (
      <Card className="box-shadow rounded-lg mr-2">
        <CardContent className="px-6">
          <div className="flex flex-col items-center justify-center py-12">
            <AlertCircle className="h-12 w-12 text-muted-foreground mb-4" />
            <h3 className="text-lg font-semibold mb-2">No Root Cause Analysis Available</h3>
            <p className="text-sm text-muted-foreground">
              Please run triage on this alert group first
            </p>
          </div>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="pb-6">
      {error && (
        <Card className="mb-4 border-destructive">
          <CardContent className="py-4 text-sm text-destructive">
            Failed to load incident intelligence: {error.message}
          </CardContent>
        </Card>
      )}
      {incident && (
        <>
          <Card className="box-shadow rounded-lg mr-2 mb-4">
            <CardContent className="space-y-4 p-6">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <h3 className="text-lg font-semibold">Root Cause Analysis</h3>
                  <p className="mt-2 text-sm text-muted-foreground">
                    {incident.rca.root_cause_summary || "RCA is not available yet."}
                  </p>
                </div>
                {incident.rca.confidence_level && (
                  <span className="shrink-0 rounded-full bg-muted px-3 py-1 text-sm font-medium">
                    {incident.rca.confidence_level} confidence
                  </span>
                )}
              </div>

              {incident.rca.confidence_reasoning && (
                <p className="text-sm text-muted-foreground">
                  {incident.rca.confidence_reasoning}
                </p>
              )}

              {incident.rca.evidence_collected.length > 0 && (
                <section>
                  <h4 className="font-medium">Evidence collected</h4>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
                    {incident.rca.evidence_collected.map((item, index) => (
                      <li key={`${index}-${item}`}>{item}</li>
                    ))}
                  </ul>
                </section>
              )}

              {incident.rca.resolution_steps.length > 0 && (
                <section>
                  <h4 className="font-medium">Suggested resolution steps</h4>
                  <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm">
                    {incident.rca.resolution_steps.map((step, index) => (
                      <li key={`${index}-${step}`}>{step}</li>
                    ))}
                  </ol>
                </section>
              )}

              <div className="flex items-center justify-between border-t pt-4">
                <span className="text-sm text-muted-foreground">
                  Status: {incident.status}
                </span>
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
                      {requestRunbookProposal.isPending ? (
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      ) : (
                        <FilePlus2 className="mr-2 h-4 w-4" />
                      )}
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

          <div className="grid gap-4 lg:grid-cols-2">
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
                        <p className="mt-1 text-xs text-muted-foreground">
                          {match.service_name}
                        </p>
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

            <Card className="box-shadow rounded-lg mr-2">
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
                        <p className="mt-2 line-clamp-3 whitespace-pre-wrap text-sm text-muted-foreground">
                          {runbook.content}
                        </p>
                        <Button
                          className="mt-2"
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
                          Link runbook
                        </Button>
                      </article>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </>
      )}
      {!incident && (
        <Card className="box-shadow rounded-lg mr-2">
          <CardContent className="px-6">
            {rootCause ? (
              <RootCauseContent content={rootCause.content} />
            ) : (
              <p className="py-4 text-sm text-muted-foreground">
                Incident analysis is still being prepared.
              </p>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
