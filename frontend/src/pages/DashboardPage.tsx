import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  ArrowRight,
  BrainCircuit,
  ClipboardCheck,
  FileText,
  FlaskConical,
  Plus,
} from 'lucide-react';
import { documentsApi, knowledgeApi, runsApi } from '../api/endpoints';
import { useAuth } from '../contexts/AuthContext';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState, ErrorBanner, PageSkeleton } from '../components/FeedbackStates';

export function DashboardPage() {
  const { activeWorkspace, canReview } = useAuth();
  const wsId = activeWorkspace?.id;

  const recentRunsQuery = useQuery({
    queryKey: ['runs', 'dashboard', wsId],
    queryFn: () => runsApi.list({ page: 1, page_size: 10 }),
    enabled: Boolean(wsId),
  });

  const pendingPlanQuery = useQuery({
    queryKey: ['runs', 'pending-plan', wsId],
    queryFn: () => runsApi.list({ status: 'waiting_plan_approval', page: 1, page_size: 5 }),
    enabled: Boolean(wsId),
  });

  const pendingReportQuery = useQuery({
    queryKey: ['runs', 'pending-report', wsId],
    queryFn: () => runsApi.list({ status: 'waiting_report_approval', page: 1, page_size: 5 }),
    enabled: Boolean(wsId),
  });

  const docsQuery = useQuery({
    queryKey: ['documents', 'count', wsId],
    queryFn: () => documentsApi.list({ only_latest: true, page: 1, page_size: 1 }),
    enabled: Boolean(wsId),
  });

  const knowledgeQuery = useQuery({
    queryKey: ['knowledge', 'count', wsId],
    queryFn: () => knowledgeApi.list({ status: 'active', page: 1, page_size: 1 }),
    enabled: Boolean(wsId),
  });

  if (recentRunsQuery.isLoading) {
    return <PageSkeleton />;
  }

  const recentRuns = recentRunsQuery.data?.items ?? [];
  const totalRuns = recentRunsQuery.data?.total ?? 0;
  const pendingApprovals =
    (pendingPlanQuery.data?.total ?? 0) + (pendingReportQuery.data?.total ?? 0);
  const totalDocs = docsQuery.data?.total ?? 0;
  const totalKnowledge = knowledgeQuery.data?.total ?? 0;

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
            Workspace overview
          </h1>
          <p className="mt-1 text-sm text-stone-600">
            {activeWorkspace
              ? `Monitoring runs, indexed evidence, and reviewer gates in ${activeWorkspace.name}.`
              : 'Monitoring your active research workspace.'}
          </p>
        </div>
        <Link
          to="/runs/new"
          className="inline-flex items-center justify-center gap-2 rounded-lg bg-teal-700 px-4 py-2.5 text-sm font-medium text-white hover:bg-teal-800 transition"
        >
          <Plus className="h-4 w-4" />
          New research
        </Link>
      </header>

      {recentRunsQuery.isError && (
        <ErrorBanner
          error={recentRunsQuery.error}
          fallbackMessage="Unable to load workspace runs"
        />
      )}

      {pendingApprovals > 0 && (
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-amber-950">
          <div className="flex items-start gap-3">
            <ClipboardCheck className="h-5 w-5 text-amber-700 shrink-0 mt-0.5" />
            <div>
              <p className="text-sm font-semibold">
                {pendingApprovals} research{' '}
                {pendingApprovals === 1 ? 'session awaits' : 'sessions await'} human approval
              </p>
              <p className="text-xs text-amber-900/80">
                {canReview
                  ? 'Review paused research plans or draft reports to resume execution.'
                  : 'Waiting on a workspace reviewer or administrator to record a gate decision.'}
              </p>
            </div>
          </div>
          <Link
            to="/approvals"
            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-950 shrink-0"
          >
            Open approval queue
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      )}

      {/* 4 Workspace Metric Cards */}
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-stone-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs font-medium text-stone-500">
            <span>Research Runs</span>
            <Activity className="h-4 w-4 text-teal-700" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-stone-900">{totalRuns}</p>
          <Link
            to="/history"
            className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-teal-700 hover:underline"
          >
            Browse archive <ArrowRight className="h-3 w-3" />
          </Link>
        </div>

        <div className="rounded-xl border border-stone-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs font-medium text-stone-500">
            <span>Pending Approvals</span>
            <ClipboardCheck className="h-4 w-4 text-amber-700" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-stone-900">{pendingApprovals}</p>
          <Link
            to="/approvals"
            className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-teal-700 hover:underline"
          >
            Review queue <ArrowRight className="h-3 w-3" />
          </Link>
        </div>

        <div className="rounded-xl border border-stone-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs font-medium text-stone-500">
            <span>Indexed Documents</span>
            <FileText className="h-4 w-4 text-stone-700" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-stone-900">{totalDocs}</p>
          <Link
            to="/documents"
            className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-teal-700 hover:underline"
          >
            Manage corpus <ArrowRight className="h-3 w-3" />
          </Link>
        </div>

        <div className="rounded-xl border border-stone-200 bg-white p-4">
          <div className="flex items-center justify-between text-xs font-medium text-stone-500">
            <span>Verified Memory</span>
            <BrainCircuit className="h-4 w-4 text-teal-700" />
          </div>
          <p className="mt-2 text-2xl font-semibold text-stone-900">{totalKnowledge}</p>
          <Link
            to="/settings"
            className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-teal-700 hover:underline"
          >
            Explore claims <ArrowRight className="h-3 w-3" />
          </Link>
        </div>
      </section>

      {/* Recent Runs Table */}
      <section className="rounded-xl border border-stone-200 bg-white overflow-hidden">
        <div className="flex items-center justify-between border-b border-stone-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-stone-900">Recent research sessions</h2>
          <Link to="/history" className="text-xs font-medium text-teal-700 hover:underline">
            View all
          </Link>
        </div>

        {recentRuns.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<FlaskConical className="h-6 w-6 text-stone-400" />}
              title="No research sessions yet"
              description="Attach a document or launch a prompt-driven investigation to see live progress here."
              action={
                <Link
                  to="/runs/new"
                  className="inline-flex items-center gap-1.5 rounded-lg bg-teal-700 px-3.5 py-2 text-xs font-medium text-white hover:bg-teal-800"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Launch first run
                </Link>
              }
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-stone-200 bg-stone-50 text-xs font-medium text-stone-500">
                <tr>
                  <th className="px-5 py-3">Title</th>
                  <th className="px-4 py-3">Mode</th>
                  <th className="px-4 py-3">Depth</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Stage</th>
                  <th className="px-5 py-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100">
                {recentRuns.map((run) => (
                  <tr key={run.session_id} className="hover:bg-stone-50/70">
                    <td className="px-5 py-3 font-medium text-stone-900">
                      <Link
                        to={`/runs/${run.session_id}`}
                        className="hover:text-teal-700 hover:underline"
                      >
                        {run.title}
                      </Link>
                    </td>
                    <td className="px-4 py-3 text-xs capitalize text-stone-600">
                      {run.execution_mode}
                    </td>
                    <td className="px-4 py-3 text-xs capitalize text-stone-600">
                      {run.research_depth}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={run.status} />
                    </td>
                    <td className="px-4 py-3 text-xs text-stone-600">{run.current_stage}</td>
                    <td className="px-5 py-3 text-right">
                      <Link
                        to={`/runs/${run.session_id}`}
                        className="text-xs font-medium text-teal-700 hover:underline"
                      >
                        Inspect
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
