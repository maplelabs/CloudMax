import { Card, CardContent } from "../ui/card";
import { AlertCircle, Loader2 } from "lucide-react";
import { RootCauseContent } from "../alert-details/RootCauseContent";
import { useIncidentForAlertGroup } from "../../hooks/useIncidents";

interface GroupRootCauseTabProps {
  groupId: string;
  rootCause?: {
    content: string;
  } | null;
}

export function GroupRootCauseTab({ groupId, rootCause }: GroupRootCauseTabProps) {
  const { data: incident, isLoading, error } = useIncidentForAlertGroup(groupId);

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

              <div className="border-t pt-4">
                <span className="text-sm text-muted-foreground">
                  Status: {incident.status}
                </span>
              </div>
            </CardContent>
          </Card>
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
