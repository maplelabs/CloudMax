import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import apiClient from "../service/api";

// Types for Alert Group Details
export interface AlertGroupDetail {
  id: string;
  group_name: string;
  alert_count: number;
  severity: "P1" | "P2" | "P3";
  triage_status: string;
  status: string;
  grouping_confidence?: number | null;
  grouping_reasoning?: string | null;
  tokens_used?: number | null;
  price_usd?: number | null;
  processing_time_sec?: number | null;
  thread_id?: string;
  created_at: string;
  updated_at: string;
  alerts: Array<{
    id: number;
    alert_name: string;
    severity: string;
    alert_status: string;
    alert_source: string;
    created_at: string;
  }>;
}

export interface TriageJourney {
  alert_id: string;
  messages: Array<{
    role: string;
    content: string;
    timestamp?: string;
    tool_calls?: any[];
  }>;
}

export interface RootCauseAnalysis {
  content: string;
}

export interface GroupEvaluation {
  average_score_percent: number;
  reason: string;
  score_criteria_cards: Array<{
    title: string;
    score_percent: number;
    description: string;
  }>;
  status?: string;
}

export interface RemediationStep {
  title: string;
  description: string;
  action_type: string;
  command?: string | null;
  risk_level: string;
  expected_outcome?: string | null;
  evidence?: string | null;
  approval_status?: "approved" | "rejected" | null;
  approved_by?: string | null;
  reviewed_at?: string | null;
  rejected_reason?: string | null;
}

export interface RemediationStepsResponse {
  status: string;
  summary?: string | null;
  steps: RemediationStep[];
  requires_human_approval: boolean;
  message?: string | null;
  // When this specific plan was generated. Echoed back on approve/reject calls so
  // a decision made against a plan that has since been regenerated is rejected
  // (409) instead of silently attaching to an unrelated new plan's step.
  plan_version?: string | null;
}

// Fetch functions
export const fetchAlertGroupById = async (id: string): Promise<AlertGroupDetail> => {
  const response = await apiClient.get(`/alert-groups/${id}`);
  const group = response.data;
  return {
    ...group,
    alerts: group.alerts.map((alert: { id: string | number }) => ({
      ...alert,
      id: Number(alert.id),
    })),
  };
};

export const fetchGroupTriage = async (groupId: string): Promise<TriageJourney> => {
  const response = await apiClient.get(`/alert-groups/${groupId}/triage`);
  return response.data;
};

export const fetchGroupRootCause = async (groupId: string): Promise<RootCauseAnalysis> => {
  const response = await apiClient.get(`/alert-groups/${groupId}/root-cause`);
  return response.data;
};

export const fetchGroupEvaluation = async (groupId: string): Promise<GroupEvaluation> => {
  const response = await apiClient.get(`/alert-groups/${groupId}/evaluation`);
  return response.data;
};

export const fetchGroupRemediationSteps = async (groupId: string): Promise<RemediationStepsResponse> => {
  const response = await apiClient.get(`/alert-groups/${groupId}/remediation-steps`);
  return response.data;
};

export const approveGroupRemediationStep = async (
  { groupId, stepIndex, planVersion }: { groupId: string; stepIndex: number; planVersion?: string | null }
) => {
  const response = await apiClient.post(
    `/alert-groups/${groupId}/remediation-steps/${stepIndex}/approve`, { plan_version: planVersion }
  );
  return response.data;
};

export const rejectGroupRemediationStep = async (
  { groupId, stepIndex, reason, planVersion }:
    { groupId: string; stepIndex: number; reason?: string; planVersion?: string | null }
) => {
  const response = await apiClient.post(
    `/alert-groups/${groupId}/remediation-steps/${stepIndex}/reject`, { reason, plan_version: planVersion }
  );
  return response.data;
};

export const regenerateGroupRemediationSteps = async (groupId: string) => {
  const response = await apiClient.post(`/alert-groups/${groupId}/remediation-steps/regenerate`);
  return response.data;
};

export const addAlertsToGroup = async (groupId: string, alertIds: string[]) => {
  const response = await apiClient.post(`/alert-groups/${groupId}/add-alerts`, {
    alert_ids: alertIds
  });
  return response.data;
};

export const startGroupTriage = async (groupId: string) => {
  const response = await apiClient.post(`/alert-groups/${groupId}/triage`);
  return response.data;
};

export const triggerGroupEvaluation = async (groupId: string) => {
  const response = await apiClient.post(`/alert-groups/${groupId}/evaluation`);
  return response.data;
};

// React Query hooks
export const useAlertGroupDetail = (id: string) => {
  return useQuery({
    queryKey: ['alert-group', id],
    queryFn: () => fetchAlertGroupById(id),
    enabled: !!id,
    staleTime: 0,
    gcTime: 0,
  });
};

export const useGroupTriage = (groupId: string) => {
  return useQuery({
    queryKey: ['group-triage', groupId],
    queryFn: () => fetchGroupTriage(groupId),
    enabled: !!groupId,
    staleTime: 0,
    gcTime: 0,
  });
};

export const useGroupRootCause = (groupId: string) => {
  return useQuery({
    queryKey: ['group-root-cause', groupId],
    queryFn: () => fetchGroupRootCause(groupId),
    enabled: !!groupId,
    staleTime: 0,
    gcTime: 0,
  });
};

export const useGroupEvaluation = (groupId: string) => {
  return useQuery({
    queryKey: ['group-evaluation', groupId],
    queryFn: () => fetchGroupEvaluation(groupId),
    enabled: !!groupId,
    staleTime: 0,
    gcTime: 0,
  });
};

export const useGroupRemediationSteps = (groupId: string) => {
  return useQuery({
    queryKey: ['group-remediation-steps', groupId],
    queryFn: () => fetchGroupRemediationSteps(groupId),
    enabled: !!groupId,
    staleTime: 0,
    gcTime: 0,
  });
};

export const useApproveGroupRemediationStep = (groupId: string) => {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ stepIndex, planVersion }: { stepIndex: number; planVersion?: string | null }) =>
      approveGroupRemediationStep({ groupId, stepIndex, planVersion }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['group-remediation-steps', groupId] });
    },
  });
};

export const useRejectGroupRemediationStep = (groupId: string) => {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ stepIndex, reason, planVersion }:
      { stepIndex: number; reason?: string; planVersion?: string | null }) =>
      rejectGroupRemediationStep({ groupId, stepIndex, reason, planVersion }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['group-remediation-steps', groupId] });
    },
  });
};

export const useRegenerateGroupRemediationSteps = (groupId: string) => {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: () => regenerateGroupRemediationSteps(groupId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['group-remediation-steps', groupId] });
    },
  });
};

export const useAddAlertsToGroup = () => {
  const queryClient = useQueryClient();
  
  return useMutation({
    mutationFn: ({ groupId, alertIds }: { groupId: string; alertIds: string[] }) =>
      addAlertsToGroup(groupId, alertIds),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: ['alert-group', variables.groupId] });
      queryClient.invalidateQueries({ queryKey: ['ungrouped-alerts'] });
      queryClient.invalidateQueries({ queryKey: ['alert-groups'] });
    },
  });
};

export const useStartGroupTriage = () => {
  const queryClient = useQueryClient();
  
  return useMutation({
    mutationFn: (groupId: string) => startGroupTriage(groupId),
    onSuccess: (_, groupId) => {
      queryClient.invalidateQueries({ queryKey: ['alert-group', groupId] });
      queryClient.invalidateQueries({ queryKey: ['group-triage', groupId] });
    },
  });
};
