import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "../service/api";
import type {
  RunbookProposal,
  RunbookVersion,
} from "../types/runbooks";

export const useRunbookProposals = (status = "pending") =>
  useQuery<RunbookProposal[]>({
    queryKey: ["runbook-proposals", status],
    queryFn: async () => {
      const response = await apiClient.get("/runbook-proposals", {
        params: { status },
      });
      return response.data;
    },
    staleTime: 30_000,
  });

export const useApproveRunbookProposal = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      proposalId,
      title,
      content,
      changeSummary,
    }: {
      proposalId: number;
      title?: string;
      content?: string;
      changeSummary?: string;
    }) => {
      const response = await apiClient.post(
        `/runbook-proposals/${proposalId}/approve`,
        {
          title,
          content,
          change_summary: changeSummary,
        },
      );
      return response.data as RunbookProposal;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["runbook-proposals"] });
      queryClient.invalidateQueries({ queryKey: ["runbooks"] });
    },
  });
};

export const useRejectRunbookProposal = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      proposalId,
      rejectionReason,
    }: {
      proposalId: number;
      rejectionReason?: string;
    }) => {
      const response = await apiClient.post(
        `/runbook-proposals/${proposalId}/reject`,
        { rejection_reason: rejectionReason },
      );
      return response.data as RunbookProposal;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["runbook-proposals"] });
    },
  });
};

export const useRunbookVersions = (runbookId: number | null) =>
  useQuery<RunbookVersion[]>({
    queryKey: ["runbook-versions", runbookId],
    queryFn: async () => {
      const response = await apiClient.get(
        `/runbooks/${runbookId}/versions`,
      );
      return response.data;
    },
    enabled: runbookId !== null,
    staleTime: 30_000,
  });

export const useRestoreRunbookVersion = () => {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      runbookId,
      versionId,
    }: {
      runbookId: number;
      versionId: number;
    }) => {
      const response = await apiClient.post(
        `/runbooks/${runbookId}/versions/${versionId}/restore`,
        {},
      );
      return response.data as RunbookVersion;
    },
    onSuccess: (version) => {
      queryClient.invalidateQueries({
        queryKey: ["runbook-versions", version.runbook_id],
      });
      queryClient.invalidateQueries({
        queryKey: ["runbook", String(version.runbook_id)],
      });
      queryClient.invalidateQueries({ queryKey: ["runbooks"] });
    },
  });
};
