import { CheckCircle2 } from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../ui/alert-dialog";

interface ResolveIncidentDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirm: () => void;
  isResolving?: boolean;
}

export function ResolveIncidentDialog({
  open,
  onOpenChange,
  onConfirm,
  isResolving = false,
}: ResolveIncidentDialogProps) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <CheckCircle2 className="h-5 w-5 text-green-600" />
            Mark Incident as Resolved
          </AlertDialogTitle>
          <AlertDialogDescription className="text-base">
            Are you sure you want to mark this incident as resolved? This confirms the
            root cause analysis has been verified as accurate.
            <br />
            <br />
            <span className="font-medium text-foreground">
              This improves the quality of RCA suggestions for future, similar alerts by
              making this incident eligible as a "similar past incident" match. It does
              not affect runbook proposals, which are generated independently as soon as
              the root cause analysis completes.
            </span>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={isResolving}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            onClick={(e) => {
              e.preventDefault();
              onConfirm();
            }}
            disabled={isResolving}
            className="bg-green-600 hover:bg-green-700 focus:ring-green-600"
          >
            {isResolving ? "Resolving..." : "Mark as Resolved"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
