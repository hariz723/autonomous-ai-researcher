import { useMemo } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ClipboardCheck,
  Clock,
  FileText,
  Radio,
  RefreshCw,
  StopCircle,
  WifiOff,
} from 'lucide-react';
import { runsApi } from '../api/endpoints';
import { useToast } from '../contexts/ToastContext';
import { useRunEventStream } from '../hooks/useRunEventStream';
import { StatusBadge } from '../components/StatusBadge';
import { FlowProgressStepper } from '../components/FlowProgressStepper';
import { EvaluationScorecardCard } from '../components/EvaluationScorecardCard';
import { ErrorBanner, PageSkeleton } from '../components/FeedbackStates';

const ACTIVE_STATUSES = new Set([
  'queued',
  'planning',
  'waiting_plan_approval',
  'researching',
  'writing',
  'evaluating',
  'self_correcting',
  'waiting_report_approval',
  'finalizing',
]);

export function ExecutionMonitorPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const detailQuery = useQuery({
    queryKey: ['run-detail', sessionId],
    queryFn: () => runsApi.getDetail(sessionId!),
    enabled: Boolean(sessionId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (!status || !ACTIVE_STATUSES.has(status)) return false;
      return 10_000;
    },
  });

  const session = detailQuery.data;
  const initialLastSeq = session?.latest_events?.length
    ? session.latest_events[session.latest_events.length - 1].seq
    : 0;

  const { events: liveEvents, connectionState, isFallbackPolling } = useRunEventStream(
    sessionId,
    session?.status,
    initialLastSeq,
  );

  const cancelMutation = useMutation({
    mutationFn: () => runsApi.cancel(sessionId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['run-detail', sessionId] });
      pushToast({ title: 'Cancellation requested', variant: 'info' });
    },
    onError: (err) => {
      pushToast({
        title: 'Cancel failed',
        message: err instanceof Error ? err.message : 'Unable to cancel session',
        variant: 'error',
      });
    },
  });

  const retryMutation = useMutation({
    mutationFn: () => runsApi.retry(sessionId!),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['run-detail', sessionId] });
      pushToast({ title: 'Session re-queued', variant: 'success' });
    },
    onError: (err) => {
      pushToast({
        title: 'Retry failed',
        message: err instanceof Error ? err.message : 'Unable to retry session',
        variant: 'error',
      });
    },
  });

  const mergedEvents = useMemo(() => {
    const bySeq = new Map<
      number,
      { seq: number; event_type: string; payload: Record<string, unknown>; created_at: string }
    >();
    for (const ev of session?.latest_events ?? []) {
      bySeq.set(ev.seq, {
        seq: ev.seq,
        event_type: ev.event_type,
        payload: ev.payload_json,
        created_at: ev.created_at,
      });
    }
    for (const ev of liveEvents) {
      bySeq.set(ev.seq, {
        seq: ev.seq,
        event_type: ev.event_type,
        payload: ev.payload,
        created_at: ev.timestamp ?? '',
      });
    }
    return Array.from(bySeq.values()).sort((a, b) => b.seq - a.seq);
  }, [session?.latest_events, liveEvents]);

  if (detailQuery.isLoading) {
    return <PageSkeleton />;
  }

  if (detailQuery.isError || !session) {
    return (
      <ErrorBanner
        error={detailQuery.error}
        fallbackMessage="Could not load research session details"
      />
    );
  }

  const isWaitingHITL =
    session.status === 'waiting_plan_approval' || session.status === 'waiting_report_approval';
  const canCancel = ACTIVE_STATUSES.has(session.status);
  const canRetry = session.status === 'failed' || session.status === 'cancelled';

  return (
    <div className="space-y-6">
      {/* Header */}
      <header className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={session.status} />
            <span className="text-xs font-mono text-stone-500">
              Attempt #{session.attempt_number} · v{session.version}
            </span>
            <span className="inline-flex items-center gap-1 rounded-full bg-stone-100 px-2.5 py-0.5 text-xs text-stone-600">
              {connectionState === 'connected' ? (
                <>
                  <Radio className="h-3 w-3 text-teal-600 animate-pulse" />
                  Live stream
                </>
              ) : isFallbackPolling ? (
                <>
                  <WifiOff className="h-3 w-3 text-amber-600" />
                  Polling fallback
                </>
              ) : (
                <>
                  <Clock className="h-3 w-3 text-stone-500" />
                  {connectionState === 'idle' ? 'Stream closed' : 'Connecting...'}
                </>
              )}
            </span>
          </div>
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900">{session.title}</h1>
          <p className="text-sm text-stone-600 max-w-3xl">{session.prompt}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <Link
            to={`/runs/${session.session_id}/timeline`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-2 text-xs font-medium text-stone-700 hover:bg-stone-50"
          >
            Agent timeline
          </Link>
          {session.latest_report && (
            <Link
              to={`/reports/${session.latest_report.id}`}
              className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 px-3 py-2 text-xs font-medium text-white hover:bg-teal-800"
            >
              <FileText className="h-3.5 w-3.5" />
              View report v{session.latest_report.report_version}
            </Link>
          )}
          {canCancel && (
            <button
              type="button"
              onClick={() => cancelMutation.mutate()}
              disabled={cancelMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-3 py-2 text-xs font-medium text-rose-700 hover:bg-rose-50 cursor-pointer"
            >
              <StopCircle className="h-3.5 w-3.5" />
              Cancel run
            </button>
          )}
          {canRetry && (
            <button
              type="button"
              onClick={() => retryMutation.mutate()}
              disabled={retryMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded-lg bg-stone-900 px-3 py-2 text-xs font-medium text-white hover:bg-stone-800 cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Retry run
            </button>
          )}
        </div>
      </header>

      {/* HITL Banner */}
      {isWaitingHITL && (
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between rounded-xl border border-amber-300 bg-amber-50 px-4 py-3">
          <div className="flex items-start gap-2.5 text-amber-950">
            <ClipboardCheck className="h-5 w-5 text-amber-700 shrink-0 mt-0.5" />
            <div>
              <p className="text-sm font-semibold">
                Paused at{' '}
                {session.status === 'waiting_plan_approval'
                  ? 'Research Plan Approval'
                  : 'Final Report Approval'}
              </p>
              <p className="text-xs text-amber-900/80">
                A reviewer must approve or request revisions in the HITL queue to continue.
              </p>
            </div>
          </div>
          <Link
            to={`/approvals?session=${session.session_id}`}
            className="inline-flex items-center rounded-lg bg-amber-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-amber-950 shrink-0"
          >
            Review &amp; decide
          </Link>
        </div>
      )}

      {session.error_summary && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900">
          <span className="font-semibold">Session error: </span>
          {session.error_summary}
        </div>
      )}

      {/* Flow Stepper */}
      <FlowProgressStepper
        status={session.status}
        selfCorrectionCount={session.self_correction_count}
      />

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Research Plan Card */}
        <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-3">
          <h2 className="text-sm font-semibold text-stone-900">Research plan</h2>
          {!session.research_plan_json ? (
            <p className="text-xs text-stone-500">
              Plan will appear once the planning crew completes decomposition.
            </p>
          ) : (
            <div className="space-y-3">
              {session.research_plan_json.objective && (
                <p className="text-sm text-stone-800">{session.research_plan_json.objective}</p>
              )}
              {session.research_plan_json.sub_questions &&
                session.research_plan_json.sub_questions.length > 0 && (
                  <ul className="space-y-2">
                    {session.research_plan_json.sub_questions.map((sq) => (
                      <li
                        key={sq.question_id}
                        className="rounded-lg border border-stone-200 bg-stone-50 p-2.5 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2 mb-1">
                          <span className="font-mono font-semibold text-stone-700">
                            {sq.question_id}
                          </span>
                          <span className="text-stone-500">
                            {(sq.target_tracks ?? []).join(', ')}
                          </span>
                        </div>
                        <p className="text-stone-800">{sq.question}</p>
                      </li>
                    ))}
                  </ul>
                )}
            </div>
          )}
        </section>

        {/* QA Scorecard */}
        <EvaluationScorecardCard evaluations={session.evaluations} />
      </div>

      {/* Live Event Feed */}
      <section className="rounded-xl border border-stone-200 bg-white p-5">
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-sm font-semibold text-stone-900">Live execution events</h2>
          <span className="text-xs text-stone-500">{mergedEvents.length} events</span>
        </div>
        {mergedEvents.length === 0 ? (
          <p className="text-xs text-stone-500">Waiting for workflow events...</p>
        ) : (
          <ol className="space-y-2 max-h-80 overflow-y-auto">
            {mergedEvents.map((ev) => (
              <li
                key={ev.seq}
                className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 rounded-lg border border-stone-100 bg-stone-50 px-3 py-2 text-xs"
              >
                <div className="flex items-center gap-2">
                  <span className="font-mono text-stone-400">#{ev.seq}</span>
                  <span className="font-medium text-stone-800">{ev.event_type}</span>
                </div>
                <span className="font-mono text-[11px] text-stone-500 truncate max-w-md">
                  {JSON.stringify(ev.payload)}
                </span>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}
