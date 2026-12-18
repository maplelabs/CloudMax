import { ShieldAlert, Terminal, AlertCircle } from "lucide-react";
import { Card, CardContent } from "../ui/card";
import { RemediationStepsResponse } from "../../hooks/useAlertGroupDetails";

interface GroupRemediationStepsTabProps {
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

export function GroupRemediationStepsTab({ remediation }: GroupRemediationStepsTabProps) {
  if (!remediation || !remediation.steps || remediation.steps.length === 0) {
    return (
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

          {remediation.summary && <p className="text-secondary">{remediation.summary}</p>}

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
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
