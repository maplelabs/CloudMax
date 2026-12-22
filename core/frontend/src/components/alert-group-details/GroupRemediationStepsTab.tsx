import { useState } from "react";
import { ShieldAlert, Terminal, AlertCircle, Check, X, RefreshCw, Link2, FilePlus2, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { Card, CardContent } from "../ui/card";
import { Button } from "../ui/button";
import { RemediationStepsResponse } from "../../hooks/useAlertGroupDetails";
import {
  useApproveGroupRemediationStep, useRejectGroupRemediationStep, useRegenerateGroupRemediationSteps,
} from "../../hooks/useAlertGroupDetails";
import {
  linkRunbookToIncident,
  useIncidentForAlertGroup,
  useRequestRunbookProposal,
} from "../../hooks/useIncidents";

interface GroupRemediationStepsTabProps {
  groupId: string;
  remediation?: RemediationStepsResponse | null;
}

const riskBadgeClass = (risk: string) => {
  switch (risk?.toLowerCase()) {
    case "high":
      return "bg-error-light text-error border border-error";
    case "low":
      return "bg-success-light text-success border border-success";
    default:
      return "bg-warning-light text-warning border border-warning";
  }
};

export function GroupRemediationStepsTab({ groupId, remediation }: GroupRemediationStepsTabProps) {
  const [rejectingIndex, setRejectingIndex] = useState<number | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  const approveStep = useApproveGroupRemediationStep(groupId);
  const rejectStep = useRejectGroupRemediationStep(groupId);
  const regenerateSteps = useRegenerateGroupRemediationSteps(groupId);

  const { data: incident } = useIncidentForAlertGroup(groupId);
  const requestRunbookProposal = useRequestRunbookProposal();

  const runbookIntelligenceSection = incident && (
    <div className="mt-4 grid gap-4 lg:grid-cols-2">
      <Card className="box-shadow rounded-lg mr-2">
        <CardContent className="p-6 space-y-3">
          <div className="flex items-start justify-between gap-4">
            <h3 className="text-lg font-semibold">Runbook Intelligence</h3>
            {incident.rca.confidence_level && (
              <span className="shrink-0 rounded-full bg-muted px-3 py-1 text-sm font-medium">
                {incident.rca.confidence_level} confidence
              </span>
            )}
          </div>
          <p className="text-sm text-muted-foreground">
            {incident.rca.root_cause_summary || "RCA is not available yet."}
          </p>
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
  );

  const handleApprove = async (stepIndex: number) => {
    try {
      await approveStep.mutateAsync({ stepIndex, planVersion: remediation?.plan_version });
      toast.success("Remediation step approved");
    } catch (error: any) {
      if (error?.response?.status === 409) {
        toast.error("This plan was regenerated since you last viewed it. Refresh and review the new plan.");
      } else {
        toast.error("Failed to approve remediation step");
      }
    }
  };

  const handleReject = async (stepIndex: number) => {
    try {
      await rejectStep.mutateAsync({
        stepIndex, reason: rejectReason || undefined, planVersion: remediation?.plan_version,
      });
      toast.success("Remediation step rejected");
      setRejectingIndex(null);
      setRejectReason("");
    } catch (error: any) {
      if (error?.response?.status === 409) {
        toast.error("This plan was regenerated since you last viewed it. Refresh and review the new plan.");
      } else {
        toast.error("Failed to reject remediation step");
      }
    }
  };

  const handleRegenerate = async () => {
    try {
      await regenerateSteps.mutateAsync();
      toast.success("Remediation plan regeneration queued");
    } catch (error: any) {
      toast.error(error?.response?.data?.detail || "Failed to regenerate remediation plan");
    }
  };

  if (!remediation || !remediation.steps || remediation.steps.length === 0) {
    return (
      <div className="pb-6">
        <Card className="box-shadow rounded-lg mr-2">
          <CardContent className="px-6">
            <div className="flex flex-col items-center justify-center py-12">
              <AlertCircle className="h-12 w-12 text-muted-foreground mb-4" />
              <h3 className="text-lg font-semibold mb-2">No Remediation Steps Available</h3>
              <p className="text-sm text-muted-foreground">
                {remediation?.message || "Remediation steps will be generated automatically once group triage completes."}
              </p>
            </div>
          </CardContent>
        </Card>
        {runbookIntelligenceSection}
      </div>
    );
  }

  return (
    <div className="pb-6">
      <Card className="box-shadow rounded-lg mr-2">
        <CardContent className="px-6 space-y-4">
          <div className="flex items-start gap-3 bg-warning-light border border-warning rounded-md p-3">
            <ShieldAlert className="h-5 w-5 text-warning mt-0.5 shrink-0" />
            <p className="text-sm text-foreground">
              These are AI-suggested remediation steps. <strong>No action is applied automatically.</strong> A human must review and approve each step before it is performed.
            </p>
          </div>

          <div className="flex items-start justify-between gap-3">
            {remediation.summary && <p className="text-secondary">{remediation.summary}</p>}
            <Button
              size="sm"
              variant="outline"
              className="shrink-0 ml-auto"
              onClick={handleRegenerate}
              disabled={regenerateSteps.isPending}
            >
              <RefreshCw className={`h-4 w-4 ${regenerateSteps.isPending ? "animate-spin" : ""}`} />
              Regenerate
            </Button>
          </div>

          <div className="space-y-3">
            {remediation.steps.map((step, idx) => (
              <div key={idx} className="border border-border-medium rounded-lg p-4">
                <div className="flex items-center justify-between mb-2">
                  <h4 className="font-medium text-foreground">
                    {idx + 1}. {step.title}
                  </h4>
                  <span className={`text-xs px-2 py-0.5 rounded-full capitalize ${riskBadgeClass(step.risk_level)}`}>
                    {step.risk_level} risk
                  </span>
                </div>
                <p className="text-sm text-secondary mb-2">{step.description}</p>
                {step.command && (
                  <div className="flex items-start gap-2 bg-surface-secondary rounded-md p-2 mb-2">
                    <Terminal className="h-4 w-4 text-muted mt-0.5 shrink-0" />
                    <code className="text-xs break-all">{step.command}</code>
                  </div>
                )}
                <div className="flex flex-wrap gap-4 text-xs text-muted">
                  <span className="capitalize">Type: {step.action_type}</span>
                  {step.expected_outcome && <span>Expected: {step.expected_outcome}</span>}
                </div>
                {step.evidence && (
                  <p className="text-xs text-muted mt-2 italic">Evidence: {step.evidence}</p>
                )}

                <div className="mt-3 pt-3 border-t border-border-medium">
                  {step.approval_status === "approved" ? (
                    <div className="flex items-center gap-2 text-sm text-success">
                      <Check className="h-4 w-4" />
                      <span>Approved by {step.approved_by}</span>
                    </div>
                  ) : step.approval_status === "rejected" ? (
                    <div className="flex items-center gap-2 text-sm text-error">
                      <X className="h-4 w-4" />
                      <span>
                        Rejected by {step.approved_by}
                        {step.rejected_reason ? ` - ${step.rejected_reason}` : ""}
                      </span>
                    </div>
                  ) : rejectingIndex === idx ? (
                    <div className="flex items-center gap-2">
                      <input
                        type="text"
                        value={rejectReason}
                        onChange={(e) => setRejectReason(e.target.value)}
                        placeholder="Reason for rejecting (optional)"
                        className="flex-1 text-sm border border-border-medium rounded-md px-2 py-1 bg-background"
                      />
                      <Button size="sm" variant="destructive" onClick={() => handleReject(idx)} disabled={rejectStep.isPending}>
                        Confirm Reject
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => { setRejectingIndex(null); setRejectReason(""); }}>
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        className="text-success border-success hover:bg-success-light"
                        onClick={() => handleApprove(idx)}
                        disabled={approveStep.isPending}
                      >
                        <Check className="h-4 w-4" /> Approve
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="text-error border-error hover:bg-error-light"
                        onClick={() => setRejectingIndex(idx)}
                        disabled={rejectStep.isPending}
                      >
                        <X className="h-4 w-4" /> Reject
                      </Button>
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
      {runbookIntelligenceSection}
    </div>
  );
}
