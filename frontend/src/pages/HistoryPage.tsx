import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { History, Search } from 'lucide-react';
import { runsApi } from '../api/endpoints';
import { useAuth } from '../contexts/AuthContext';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState, ErrorBanner, PageSkeleton } from '../components/FeedbackStates';

const STATUS_OPTIONS = [
  '',
  'queued',
  'planning',
  'waiting_plan_approval',
  'researching',
  'writing',
  'evaluating',
  'self_correcting',
  'waiting_report_approval',
  'completed',
  'failed',
  'cancelled',
  'rejected',
];

export function HistoryPage() {
  const { activeWorkspace } = useAuth();
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState('');
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [page, setPage] = useState(1);

  const historyQuery = useQuery({
    queryKey: [
      'runs',
      'history',
      activeWorkspace?.id,
      search,
      status,
      fromDate,
      toDate,
      page,
    ],
    queryFn: () =>
      runsApi.list({
        search: search.trim() || undefined,
        status: status || undefined,
        from_date: fromDate || undefined,
        to_date: toDate || undefined,
        page,
        page_size: 20,
      }),
    enabled: Boolean(activeWorkspace?.id),
  });

  const items = historyQuery.data?.items ?? [];
  const total = historyQuery.data?.total ?? 0;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">Research history</h1>
        <p className="mt-1 text-sm text-stone-600">
          Search completed, paused, and archived investigations across your active workspace.
        </p>
      </header>

      {/* Filters */}
      <section className="grid gap-3 sm:grid-cols-4 rounded-xl border border-stone-200 bg-white p-4">
        <div className="relative sm:col-span-2">
          <Search className="h-4 w-4 text-stone-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="search"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            placeholder="Search by session title..."
            className="w-full rounded-lg border border-stone-300 bg-white pl-9 pr-3 py-2 text-sm text-stone-900"
          />
        </div>

        <select
          aria-label="Filter status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setPage(1);
          }}
          className="rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-800"
        >
          <option value="">All statuses</option>
          {STATUS_OPTIONS.filter(Boolean).map((st) => (
            <option key={st} value={st}>
              {st}
            </option>
          ))}
        </select>

        <div className="flex gap-2">
          <input
            type="date"
            aria-label="From date"
            value={fromDate}
            onChange={(e) => {
              setFromDate(e.target.value);
              setPage(1);
            }}
            className="w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-xs text-stone-800"
          />
          <input
            type="date"
            aria-label="To date"
            value={toDate}
            onChange={(e) => {
              setToDate(e.target.value);
              setPage(1);
            }}
            className="w-full rounded-lg border border-stone-300 bg-white px-2.5 py-2 text-xs text-stone-800"
          />
        </div>
      </section>

      {historyQuery.isError && (
        <ErrorBanner error={historyQuery.error} fallbackMessage="Failed to load session history" />
      )}

      {historyQuery.isLoading ? (
        <PageSkeleton />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<History className="h-6 w-6 text-stone-400" />}
          title="No archived sessions match"
          description="Try clearing search filters or launch a new research investigation."
        />
      ) : (
        <section className="rounded-xl border border-stone-200 bg-white overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-stone-200 bg-stone-50 text-xs font-medium text-stone-500">
                <tr>
                  <th className="px-5 py-3">Session</th>
                  <th className="px-4 py-3">Mode</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Self-corrections</th>
                  <th className="px-4 py-3">Created</th>
                  <th className="px-5 py-3 text-right">Links</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100">
                {items.map((run) => (
                  <tr key={run.session_id} className="hover:bg-stone-50/70">
                    <td className="px-5 py-3 font-medium text-stone-900">{run.title}</td>
                    <td className="px-4 py-3 text-xs capitalize text-stone-600">
                      {run.execution_mode} ({run.research_depth})
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={run.status} />
                    </td>
                    <td className="px-4 py-3 text-xs text-stone-600">
                      {run.self_correction_count}
                    </td>
                    <td className="px-4 py-3 text-xs text-stone-500">
                      {new Date(run.created_at).toLocaleDateString()}
                    </td>
                    <td className="px-5 py-3 text-right space-x-3">
                      <Link
                        to={`/runs/${run.session_id}`}
                        className="text-xs font-medium text-teal-700 hover:underline"
                      >
                        Monitor
                      </Link>
                      <Link
                        to={`/runs/${run.session_id}/timeline`}
                        className="text-xs font-medium text-stone-600 hover:underline"
                      >
                        Timeline
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between border-t border-stone-200 px-5 py-3 text-xs text-stone-600">
            <span>
              Showing {items.length} of {total} runs
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="rounded border border-stone-300 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={!historyQuery.data?.has_next}
                onClick={() => setPage((p) => p + 1)}
                className="rounded border border-stone-300 px-2.5 py-1 disabled:opacity-40 cursor-pointer"
              >
                Next
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
