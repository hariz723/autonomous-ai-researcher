import { useState } from 'react';
import { ApiProblemError } from '../api/client';
import { runsApi } from '../api/endpoints';
import { useToast } from '../contexts/ToastContext';
import type { ResearchSessionDetail } from '../types/api';
import { ErrorBanner } from './FeedbackStates';

export function HITLDecisionForm({
  session,
  onSuccess,
  onVersionConflict,
}: {
  session: ResearchSessionDetail;
  onSuccess: () => void;
  onVersionConflict: () => void;
}) {
  const { pushToast } = useToast();
  const [feedback, setFeedback] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const gateType: 'plan_approval' | 'report_approval' =
    session.hitl_gate === 'plan_approval' ? 'plan_approval' : 'report_approval';

  const handleDecision = async (
    decision: 'approved' | 'rejected',
    rejectionMode?: 'request_revision' | 'terminal_reject',
  ) => {
    setError(null);
    if (decision === 'rejected' && !feedback.trim()) {
      setError(new Error('Feedback is required when rejecting or requesting revision.'));
      return;
    }

    setSubmitting(true);
    try {
      await runsApi.submitDecision(session.session_id, {
        gate_type: gateType,
        decision,
        rejection_mode: rejectionMode,
        feedback: feedback.trim() || undefined,
        expected_version: session.version,
      });
      pushToast({
        title:
          decision === 'approved'
            ? 'Approval recorded'
            : rejectionMode === 'request_revision'
              ? 'Revision requested'
              : 'Run rejected',
        variant: decision === 'approved' ? 'success' : 'warning',
      });
      setFeedback('');
      onSuccess();
    } catch (err) {
      if (err instanceof ApiProblemError && err.status === 409) {
        pushToast({
          title: 'State changed by another reviewer',
          message: 'Refreshing the latest session snapshot.',
          variant: 'warning',
        });
        onVersionConflict();
      }
      setError(err);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-4 rounded-lg border border-[#E4E7EC] bg-white p-4">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-sm font-semibold text-[#101828]">
            Human Decision ({gateType === 'plan_approval' ? 'Plan Approval' : 'Report Approval'})
          </h3>
          <p className="mt-0.5 text-xs text-[#475467]">
            Lock version <span className="font-mono">{session.version}</span> · Human revisions{' '}
            <span className="font-mono">{session.human_revision_count}</span>
          </p>
        </div>
      </div>

      <ErrorBanner error={error} />

      <div>
        <label htmlFor="hitl-feedback" className="block text-xs font-medium text-[#475467]">
          Reviewer feedback (required for revisions or rejection)
        </label>
        <textarea
          id="hitl-feedback"
          rows={3}
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          placeholder="Describe verification notes, missing citations, or revision instructions..."
          className="mt-1.5 w-full rounded-md border border-[#E4E7EC] bg-white px-3 py-2 text-sm text-[#101828] focus:border-[#1D4ED8] focus:outline-none"
        />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={submitting}
          onClick={() => void handleDecision('approved')}
          className="rounded-md bg-[#047857] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#065F46] disabled:opacity-50"
        >
          Approve
        </button>
        <button
          type="button"
          disabled={submitting}
          onClick={() => void handleDecision('rejected', 'request_revision')}
          className="rounded-md border border-[#FDE68A] bg-[#FEF3C7] px-3.5 py-2 text-xs font-semibold text-[#B45309] hover:bg-[#FDE68A] disabled:opacity-50"
        >
          Request Revision
        </button>
        <button
          type="button"
          disabled={submitting}
          onClick={() => void handleDecision('rejected', 'terminal_reject')}
          className="rounded-md border border-[#FECACA] bg-[#FEF2F2] px-3.5 py-2 text-xs font-semibold text-[#B91C1C] hover:bg-[#FEE2E2] disabled:opacity-50"
        >
          Terminal Reject
        </button>
      </div>
    </div>
  );
}
