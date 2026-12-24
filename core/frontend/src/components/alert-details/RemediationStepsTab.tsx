import { useState } from "react";
import { RefreshCw, Clock, ShieldAlert, Terminal, Check, X } from "lucide-react";
import { toast } from "sonner";
import { Card, CardContent } from "../ui/card";
import { Button } from "../ui/button";
import { RemediationStepsResponse } from "../../types/alerts";
import {
  useApproveRemediationStep, useRejectRemediationStep, useRegenerateRemediationSteps,
} from "../../hooks/useAlerts";
import { useIncidentForAlert } from "../../hooks/useIncidents";
import { RunbookIntelligenceSection } from "../incident-intelligence/RunbookIntelligenceSection";

interface RemediationStepsTabProps {
  alertId: string;
  remediation?: RemediationStepsResponse | null;
  remediationLoading: boolean;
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

export const RemediationStepsTab = ({ alertId, remediation, remediationLoading }: RemediationStepsTabProps) => {
  const [rejectingIndex, setRejectingIndex] = useState<number | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  const approveStep = useApproveRemediationStep(alertId);
  const rejectStep = useRejectRemediationStep(alertId);
  const regenerateSteps = useRegenerateRemediationSteps(alertId);

  const { data: incident } = useIncidentForAlert(alertId);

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

  return (
    <div className="pb-6">
      <Card className="box-shadow rounded-lg mr-2">
        <CardContent className="px-6">
          {remediationLoading ? (
            <div className="text-center py-16">
              <RefreshCw className="h-8 w-8 animate-spin mx-auto mb-4 text-muted" />
              <p className="text-secondary">Loading remediation steps...</p>
            </div>
          ) : remediation && remediation.steps && remediation.steps.length > 0 ? (
            <div className="space-y-4">
              <div className="flex items-start gap-3 bg-warning-light border border-warning rounded-md p-3">
                <ShieldAlert className="h-5 w-5 text-warning mt-0.5 shrink-0" />
                <p className="text-sm text-foreground">
                  These are AI-suggested remediation steps. <strong>No action is applied automatically.</strong> A human must review and approve each step before it is performed.
                </p>
              </div>

              <div className="flex items-start justify-between gap-3">
                {remediation.summary && (
                  <p className="text-secondary">{remediation.summary}</p>
                )}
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
            </div>
          ) : (
            <div className="text-center py-16">
              <div className="max-w-md mx-auto">
                <div className="mb-4">
                  <div className="mx-auto w-12 h-12 bg-surface-secondary rounded-full flex items-center justify-center">
                    <Clock className="h-6 w-6 text-muted" />
                  </div>
                </div>
                <h3 className="text-lg font-medium text-foreground mb-2">No Remediation Steps Yet</h3>
                <p className="text-secondary">
                  {remediation?.message || "Remediation steps will be generated automatically once triage completes."}
                </p>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {incident && <RunbookIntelligenceSection incident={incident} />}
    </div>
  );
};
