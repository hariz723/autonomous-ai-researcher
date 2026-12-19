import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ClipboardCheck, ExternalLink, ShieldAlert } from 'lucide-react';
import { runsApi } from '../api/endpoints';
import { useAuth } from '../contexts/AuthContext';
import { useToast } from '../contexts/ToastContext';
import { StatusBadge } from '../components/StatusBadge';
import { EvaluationScorecardCard } from '../components/EvaluationScorecardCard';
import { HITLDecisionForm } from '../components/HITLDecisionForm';
import { RoleGate } from '../components/RoleGate';
import { EmptyState, ErrorBanner, PageSkeleton } from '../components/FeedbackStates';

export function ApprovalDashboardPage() {
  const { activeWorkspace } = useAuth();
  const { pushToast } = useToast();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  const planQueueQuery = useQuery({
    queryKey: ['runs', 'approvals-plan', activeWorkspace?.id],
    queryFn: () => runsApi.list({ status: 'waiting_plan_approval', page: 1, page_size: 25 }),
    enabled: Boolean(activeWorkspace?.id),
  });

  const reportQueueQuery = useQuery({
    queryKey: ['runs', 'approvals-report', activeWorkspace?.id],
    queryFn: () => runsApi.list({ status: 'waiting_report_approval', page: 1, page_size: 25 }),
    enabled: Boolean(activeWorkspace?.id),
  });

  const queueItems = useMemo(() => {
    const merged = [
      ...(planQueueQuery.data?.items ?? []),
      ...(reportQueueQuery.data?.items ?? []),
    ];
    return merged.sort(
      (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
    );
  }, [planQueueQuery.data?.items, reportQueueQuery.data?.items]);

  const requestedId = searchParams.get('session');
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(requestedId);

  useEffect(() => {
    if (requestedId) {
      setSelectedSessionId(requestedId);
    } else if (!selectedSessionId && queueItems.length > 0) {
      setSelectedSessionId(queueItems[0].session_id);
    }
  }, [requestedId, queueItems, selectedSessionId]);

  const detailQuery = useQuery({
    queryKey: ['run-detail', selectedSessionId],
    queryFn: () => runsApi.getDetail(selectedSessionId!),
    enabled: Boolean(selectedSessionId),
  });

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ['runs'] });
    if (selectedSessionId) {
      queryClient.invalidateQueries({ queryKey: ['run-detail', selectedSessionId] });
    }
  };

  if (planQueueQuery.isLoading || reportQueueQuery.isLoading) {
    return <PageSkeleton />;
  }

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          Human-in-the-Loop approvals
        </h1>
        <p className="mt-1 text-sm text-stone-600">
          Inspect paused research plans and draft reports, verify grounding scorecards, and record
          gate decisions.
        </p>
      </header>

      {(planQueueQuery.isError || reportQueueQuery.isError) && (
        <ErrorBanner
          error={planQueueQuery.error || reportQueueQuery.error}
          fallbackMessage="Unable to load pending approval queue"
        />
      )}

      {queueItems.length === 0 && !selectedSessionId ? (
        <EmptyState
          icon={<ClipboardCheck className="h-6 w-6 text-stone-400" />}
          title="Approval queue is clear"
          description="No supervised research sessions are currently waiting for plan or report sign-off."
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[320px_1fr] items-start">
          {/* Queue list */}
          <aside className="rounded-xl border border-stone-200 bg-white overflow-hidden">
            <div className="border-b border-stone-200 px-4 py-3 text-xs font-semibold text-stone-700">
              Pending gates ({queueItems.length})
            </div>
            <ul className="divide-y divide-stone-100 max-h-[600px] overflow-y-auto">
              {queueItems.map((item) => {
                const active = item.session_id === selectedSessionId;
                return (
                  <li key={item.session_id}>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedSessionId(item.session_id);
                        setSearchParams({ session: item.session_id });
                      }}
                      className={`w-full text-left px-4 py-3 transition cursor-pointer ${
                        active ? 'bg-teal-50/70 border-l-2 border-teal-700' : 'hover:bg-stone-50'
                      }`}
                    >
                      <p className="text-sm font-medium text-stone-900 line-clamp-1">
                        {item.title}
                      </p>
                      <div className="mt-1.5 flex items-center justify-between gap-2">
                        <StatusBadge status={item.status} />
                        <span className="text-[11px] font-mono text-stone-500">
                          v{item.version}
                        </span>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          </aside>

          {/* Detail & Decision Review */}
          <div className="space-y-5">
            {detailQuery.isLoading ? (
              <PageSkeleton />
            ) : detailQuery.isError || !detailQuery.data ? (
              <ErrorBanner
                error={detailQuery.error}
                fallbackMessage="Select a pending session to inspect"
              />
            ) : (
              <>
                <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <StatusBadge status={detailQuery.data.status} />
                      <span className="text-xs font-mono text-stone-500">
                        Session v{detailQuery.data.version}
                      </span>
                    </div>
                    <Link
                      to={`/runs/${detailQuery.data.session_id}`}
                      className="inline-flex items-center gap-1 text-xs font-medium text-teal-700 hover:underline"
                    >
                      Monitor session <ExternalLink className="h-3 w-3" />
                    </Link>
                  </div>
                  <h2 className="text-lg font-semibold text-stone-900">
                    {detailQuery.data.title}
                  </h2>
                  <p className="text-sm text-stone-600">{detailQuery.data.prompt}</p>
                </section>

                {/* Plan Preview */}
                {detailQuery.data.research_plan_json && (
                  <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-3">
                    <h3 className="text-sm font-semibold text-stone-900">
                      Proposed research plan
                    </h3>
                    {detailQuery.data.research_plan_json.objective && (
                      <p className="text-sm text-stone-700">
                        {detailQuery.data.research_plan_json.objective}
                      </p>
                    )}
                    {detailQuery.data.research_plan_json.sub_questions && (
                      <ul className="space-y-1.5 text-xs text-stone-700">
                        {detailQuery.data.research_plan_json.sub_questions.map((sq) => (
                          <li
                            key={sq.question_id}
                            className="rounded border border-stone-200 bg-stone-50 px-3 py-2"
                          >
                            <span className="font-mono font-semibold">{sq.question_id}:</span>{' '}
                            {sq.question}
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                )}

                {/* Report Preview when report gate */}
                {detailQuery.data.latest_report && (
                  <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-2">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-stone-900">
                        Draft report v{detailQuery.data.latest_report.report_version}
                      </h3>
                      <Link
                        to={`/reports/${detailQuery.data.latest_report.id}`}
                        className="text-xs font-medium text-teal-700 hover:underline"
                      >
                        Open full report &amp; citations
                      </Link>
                    </div>
                    <p className="text-sm text-stone-700">
                      {detailQuery.data.latest_report.executive_summary}
                    </p>
                  </section>
                )}

                {detailQuery.data.evaluations.length > 0 && (
                  <EvaluationScorecardCard evaluations={detailQuery.data.evaluations} />
                )}

                {/* Reviewer Decision Form */}
                <RoleGate
                  allowedRoles={['reviewer', 'admin']}
                  fallback={
                    <div className="flex items-start gap-2.5 rounded-xl border border-stone-200 bg-stone-50 p-4 text-xs text-stone-700">
                      <ShieldAlert className="h-4 w-4 text-stone-500 shrink-0 mt-0.5" />
                      <span>
                        Reviewer or administrator role is required to submit HITL gate decisions.
                      </span>
                    </div>
                  }
                >
                  {detailQuery.data.status === 'waiting_plan_approval' ||
                  detailQuery.data.status === 'waiting_report_approval' ? (
                    <HITLDecisionForm
                      session={detailQuery.data}
                      onSuccess={() => {
                        pushToast({ title: 'Approval decision recorded', variant: 'success' });
                        refreshAll();
                      }}
                      onVersionConflict={() => {
                        pushToast({
                          title: 'Version conflict detected',
                          message:
                            'Another update modified this session. The latest version has been loaded.',
                          variant: 'warning',
                        });
                        refreshAll();
                      }}
                    />
                  ) : (
                    <p className="text-xs text-stone-500">
                      This session is currently in state `{detailQuery.data.status}` and does not
                      have an open approval gate.
                    </p>
                  )}
                </RoleGate>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
