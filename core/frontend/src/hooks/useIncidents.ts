import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { isAxiosError } from "axios";
import apiClient from "../service/api";
import type { RunbookProposal } from "../types/runbooks";

export interface SimilarIncident {
  id: number;
  title: string;
  service_name: string;
  root_cause_summary: string | null;
  resolution_steps: string[];
  similarity_score: number;
}

export interface SimilarRunbook {
  id: number;
  title: string;
  content: string;
  similarity_score: number;
}

export interface IncidentDetails {
  id: number;
  source_alert_group_id: number | null;
  service_name: string;
  title: string;
  status: string;
  error_logs: string;
  rca: {
    root_cause_summary: string | null;
    evidence_collected: string[];
    confidence_level: "High" | "Medium" | "Low" | null;
    confidence_reasoning: string | null;
    resolution_steps: string[];
  };
  rca_verified: boolean;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
  similar_incidents: SimilarIncident[];
  similar_runbooks: SimilarRunbook[];
  timeline: Array<{
    id: number;
    event_type: string;
    description: string;
    details: Record<string, unknown>;
    occurred_at: string;
  }>;
}

export const useIncidentForAlertGroup = (groupId: string) =>
  useQuery<IncidentDetails>({
    queryKey: ["incident-for-alert-group", groupId],
    queryFn: async () => {
      const response = await apiClient.get(
        `/incidents/by-alert-group/${groupId}`,
      );
      return response.data;
    },
    enabled: Boolean(groupId),
    retry: false,
    staleTime: 30_000,
    refetchInterval: (query) => {
      const queryError = query.state.error;
      return isAxiosError(queryError) && queryError.response?.status === 404
        ? 5_000
        : false;
    },
  });

export const useIncidentForAlert = (alertId: string) =>
  useQuery<IncidentDetails>({
    queryKey: ["incident-for-alert", alertId],
    queryFn: async () => {
      const response = await apiClient.get(`/incidents/by-alert/${alertId}`);
      return response.data;
    },
    enabled: Boolean(alertId),
    retry: false,
    staleTime: 30_000,
    refetchInterval: (query) => {
      const queryError = query.state.error;
      return isAxiosError(queryError) && queryError.response?.status === 404
        ? 5_000
        : false;
    },
  });

export const useIncident = (incidentId: number | null) =>
  useQuery<IncidentDetails>({
    queryKey: ["incident", incidentId],
    queryFn: async () => {
      const response = await apiClient.get(`/incidents/${incidentId}`);
      return response.data;
    },
    enabled: incidentId !== null,
    staleTime: 30_000,
  });

export const useResolveIncident = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (incidentId: number) => {
      const response = await apiClient.post(`/incidents/${incidentId}/resolve`, {
        verified: true,
      });
      return response.data as IncidentDetails;
    },
    onSuccess: (incident) => {
      if (incident.source_alert_group_id !== null) {
        queryClient.invalidateQueries({
          queryKey: [
            "incident-for-alert-group",
            String(incident.source_alert_group_id),
          ],
        });
      }
      queryClient.invalidateQueries({
        queryKey: ["incident", incident.id],
      });
      queryClient.invalidateQueries({
        queryKey: ["incident-for-alert"],
      });
    },
  });
};

export const useRequestRunbookProposal = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (incidentId: number) => {
      const response = await apiClient.post(
        `/incidents/${incidentId}/runbook-proposals`,
      );
      return response.data as RunbookProposal;
    },
    onSuccess: (proposal) => {
      queryClient.invalidateQueries({ queryKey: ["runbook-proposals"] });
      if (proposal.source_incident_id !== null) {
        queryClient.invalidateQueries({
          queryKey: ["incident", proposal.source_incident_id],
        });
      }
    },
  });
};

export const linkRunbookToIncident = async (
  incidentId: number,
  runbookId: number,
): Promise<void> => {
  await apiClient.post(`/incidents/${incidentId}/runbooks/${runbookId}`);
};
