import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, Bot, ChevronDown, ChevronRight, Wrench } from 'lucide-react';
import { runsApi } from '../api/endpoints';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState, ErrorBanner, PageSkeleton } from '../components/FeedbackStates';

export function AgentTimelinePage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const [selectedCrew, setSelectedCrew] = useState<string>('all');
  const [expandedTaskIds, setExpandedTaskIds] = useState<Record<string, boolean>>({});

  const timelineQuery = useQuery({
    queryKey: ['run-timeline', sessionId],
    queryFn: () => runsApi.getTimeline(sessionId!),
    enabled: Boolean(sessionId),
  });

  const detailQuery = useQuery({
    queryKey: ['run-detail', sessionId],
    queryFn: () => runsApi.getDetail(sessionId!),
    enabled: Boolean(sessionId),
  });

  const crews = useMemo(() => {
    const names = new Set<string>();
    for (const agent of timelineQuery.data?.agent_executions ?? []) {
      names.add(agent.crew_name);
    }
    return ['all', ...Array.from(names)];
  }, [timelineQuery.data?.agent_executions]);

  const toggleTask = (id: string) => {
    setExpandedTaskIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  if (timelineQuery.isLoading) {
    return <PageSkeleton />;
  }

  if (timelineQuery.isError || !timelineQuery.data) {
    return (
      <ErrorBanner
        error={timelineQuery.error}
        fallbackMessage="Could not load agent execution timeline"
      />
    );
  }

  const { agent_executions, task_executions, run_events } = timelineQuery.data;
  const filteredAgents =
    selectedCrew === 'all'
      ? agent_executions
      : agent_executions.filter((a) => a.crew_name === selectedCrew);

  return (
    <div className="space-y-6">
      <header className="space-y-2">
        <Link
          to={`/runs/${sessionId}`}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-teal-700 hover:underline"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to live monitor
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          Agent &amp; task execution timeline
        </h1>
        {detailQuery.data && (
          <p className="text-sm text-stone-600">{detailQuery.data.title}</p>
        )}
      </header>

      {/* Crew Filter Pills */}
      <div className="flex flex-wrap gap-2">
        {crews.map((crew) => (
          <button
            key={crew}
            type="button"
            onClick={() => setSelectedCrew(crew)}
            className={`rounded-full px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
              selectedCrew === crew
                ? 'bg-stone-900 text-white'
                : 'border border-stone-300 bg-white text-stone-700 hover:bg-stone-50'
            }`}
          >
            {crew === 'all' ? 'All crews' : crew}
          </button>
        ))}
      </div>

      {filteredAgents.length === 0 ? (
        <EmptyState
          icon={<Bot className="h-6 w-6 text-stone-400" />}
          title="No agent executions recorded yet"
          description="Agent steps, LLM models, and tool invocations will appear as crews execute."
        />
      ) : (
        <div className="space-y-4">
          {filteredAgents.map((agent) => {
            const agentTasks = task_executions.filter((t) => t.agent_execution_id === agent.id);
            return (
              <section
                key={agent.id}
                className="rounded-xl border border-stone-200 bg-white p-5 space-y-4"
              >
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-stone-100 px-2 py-0.5 font-mono text-xs text-stone-700">
                        {agent.crew_name}
                      </span>
                      <h2 className="text-sm font-semibold text-stone-900">{agent.agent_name}</h2>
                      <StatusBadge status={agent.status} />
                    </div>
                    <p className="mt-1 text-xs text-stone-500">
                      Model: <span className="font-mono">{agent.llm_model}</span> · Iterations:{' '}
                      {agent.iteration_count}
                      {agent.duration_ms != null ? ` · ${(agent.duration_ms / 1000).toFixed(1)}s` : ''}
                    </p>
                  </div>
                </div>

                {agentTasks.length > 0 && (
                  <div className="space-y-2 border-t border-stone-100 pt-3">
                    {agentTasks.map((task) => {
                      const expanded = Boolean(expandedTaskIds[task.id]);
                      return (
                        <div
                          key={task.id}
                          className="rounded-lg border border-stone-200 bg-stone-50/70"
                        >
                          <button
                            type="button"
                            onClick={() => toggleTask(task.id)}
                            className="w-full flex items-center justify-between px-3.5 py-2.5 text-left text-xs cursor-pointer"
                          >
                            <div className="flex items-center gap-2">
                              {expanded ? (
                                <ChevronDown className="h-4 w-4 text-stone-500" />
                              ) : (
                                <ChevronRight className="h-4 w-4 text-stone-500" />
                              )}
                              <span className="font-medium text-stone-900">{task.task_name}</span>
                              <StatusBadge status={task.status} />
                            </div>
                            <span className="text-stone-500">
                              {task.tool_calls_json.length} tool call(s)
                            </span>
                          </button>

                          {expanded && (
                            <div className="border-t border-stone-200 px-3.5 py-3 space-y-2 text-xs">
                              {task.tool_calls_json.length > 0 && (
                                <div className="space-y-1">
                                  <p className="font-medium text-stone-700 inline-flex items-center gap-1">
                                    <Wrench className="h-3.5 w-3.5" /> Tool calls
                                  </p>
                                  <div className="space-y-1">
                                    {task.tool_calls_json.map((tc, idx) => (
                                      <pre
                                        key={idx}
                                        className="overflow-x-auto rounded bg-white border border-stone-200 p-2 text-[11px] text-stone-700"
                                      >
                                        {JSON.stringify(tc, null, 2)}
                                      </pre>
                                    ))}
                                  </div>
                                </div>
                              )}
                              {task.error_message && (
                                <p className="text-rose-700 font-medium">
                                  Error: {task.error_message}
                                </p>
                              )}
                              {Object.keys(task.output_summary_json ?? {}).length > 0 && (
                                <div>
                                  <p className="font-medium text-stone-700 mb-1">Output summary</p>
                                  <pre className="overflow-x-auto rounded bg-white border border-stone-200 p-2 text-[11px] text-stone-700">
                                    {JSON.stringify(task.output_summary_json, null, 2)}
                                  </pre>
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}

      {/* Chronological Run Events Audit */}
      <section className="rounded-xl border border-stone-200 bg-white p-5">
        <h2 className="text-sm font-semibold text-stone-900 mb-3">
          Persisted run events ({run_events.length})
        </h2>
        {run_events.length === 0 ? (
          <p className="text-xs text-stone-500">No events recorded yet.</p>
        ) : (
          <div className="space-y-1.5 max-h-72 overflow-y-auto">
            {run_events.map((ev) => (
              <div
                key={ev.seq}
                className="flex flex-wrap items-center justify-between gap-2 rounded bg-stone-50 px-3 py-1.5 text-xs"
              >
                <span className="font-mono text-stone-500">#{ev.seq}</span>
                <span className="font-medium text-stone-800">{ev.event_type}</span>
                <span className="ml-auto text-stone-500">
                  {new Date(ev.created_at).toLocaleTimeString()}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
