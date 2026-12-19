import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { Archive, BrainCircuit, Check, ShieldAlert, Sliders, UserCog } from 'lucide-react';
import { authApi, knowledgeApi, settingsApi } from '../api/endpoints';
import { useAuth } from '../contexts/AuthContext';
import { useToast } from '../contexts/ToastContext';
import { RoleGate } from '../components/RoleGate';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState, ErrorBanner, PageSkeleton } from '../components/FeedbackStates';
import type { KnowledgeEntryResponse, KnowledgeStatus } from '../types/api';

const thresholdSchema = z.object({
  max_self_correction_iterations: z.coerce.number().int().min(0).max(5),
  max_hitl_revisions: z.coerce.number().int().min(0).max(10),
  eval_min_grounding_score: z.coerce.number().min(0).max(1),
  eval_min_completeness_score: z.coerce.number().min(0).max(1),
  eval_min_consistency_score: z.coerce.number().min(0).max(1),
  eval_min_overall_score: z.coerce.number().min(0).max(1),
  eval_max_contradicted_claims: z.coerce.number().int().min(0).max(20),
  eval_max_unverified_critical: z.coerce.number().int().min(0).max(20),
  require_approval_for_export: z.boolean(),
});

type ThresholdFormValues = z.infer<typeof thresholdSchema>;

export function SettingsPage() {
  const { user, workspaces, activeWorkspace, setActiveWorkspace, refreshProfile } = useAuth();
  const { pushToast } = useToast();
  const queryClient = useQueryClient();

  const [activeTab, setActiveTab] = useState<'profile' | 'knowledge' | 'admin'>('profile');
  const [fullNameInput, setFullNameInput] = useState(user?.full_name ?? '');
  const [knowledgeQueryText, setKnowledgeQueryText] = useState('');
  const [knowledgeStatus, setKnowledgeStatus] = useState<KnowledgeStatus | ''>('active');
  const [editingEntry, setEditingEntry] = useState<KnowledgeEntryResponse | null>(null);
  const [editClaimText, setEditClaimText] = useState('');
  const [editTopic, setEditTopic] = useState('');

  useEffect(() => {
    if (user?.full_name) {
      setFullNameInput(user.full_name);
    }
  }, [user?.full_name]);

  const knowledgeListQuery = useQuery({
    queryKey: ['knowledge', 'explorer', activeWorkspace?.id, knowledgeQueryText, knowledgeStatus],
    queryFn: () =>
      knowledgeApi.list({
        query: knowledgeQueryText.trim() || undefined,
        status: knowledgeStatus || undefined,
        page: 1,
        page_size: 30,
      }),
    enabled: Boolean(activeWorkspace?.id) && activeTab === 'knowledge',
  });

  const runtimeQuery = useQuery({
    queryKey: ['settings', 'runtime'],
    queryFn: () => settingsApi.getRuntime(),
    enabled: user?.role === 'admin' && activeTab === 'admin',
  });

  const thresholdForm = useForm<ThresholdFormValues>({
    resolver: zodResolver(thresholdSchema),
    defaultValues: {
      max_self_correction_iterations: 2,
      max_hitl_revisions: 3,
      eval_min_grounding_score: 0.75,
      eval_min_completeness_score: 0.75,
      eval_min_consistency_score: 0.75,
      eval_min_overall_score: 0.75,
      eval_max_contradicted_claims: 0,
      eval_max_unverified_critical: 1,
      require_approval_for_export: true,
    },
  });

  useEffect(() => {
    if (runtimeQuery.data) {
      thresholdForm.reset({
        max_self_correction_iterations: runtimeQuery.data.max_self_correction_iterations,
        max_hitl_revisions: runtimeQuery.data.max_hitl_revisions,
        eval_min_grounding_score: runtimeQuery.data.eval_min_grounding_score,
        eval_min_completeness_score: runtimeQuery.data.eval_min_completeness_score,
        eval_min_consistency_score: runtimeQuery.data.eval_min_consistency_score,
        eval_min_overall_score: runtimeQuery.data.eval_min_overall_score,
        eval_max_contradicted_claims: runtimeQuery.data.eval_max_contradicted_claims,
        eval_max_unverified_critical: runtimeQuery.data.eval_max_unverified_critical,
        require_approval_for_export: runtimeQuery.data.require_approval_for_export,
      });
    }
  }, [runtimeQuery.data, thresholdForm]);

  const profileMutation = useMutation({
    mutationFn: () => authApi.updateMe(fullNameInput.trim()),
    onSuccess: async () => {
      await refreshProfile();
      pushToast({ title: 'Profile updated', variant: 'success' });
    },
    onError: (err) => {
      pushToast({
        title: 'Update failed',
        message: err instanceof Error ? err.message : 'Unable to update profile',
        variant: 'error',
      });
    },
  });

  const updateKnowledgeMutation = useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: { claim_text?: string; topic?: string; status?: KnowledgeStatus };
    }) => knowledgeApi.update(id, payload),
    onSuccess: () => {
      setEditingEntry(null);
      queryClient.invalidateQueries({ queryKey: ['knowledge'] });
      pushToast({ title: 'Knowledge claim updated', variant: 'success' });
    },
  });

  const thresholdMutation = useMutation({
    mutationFn: (values: ThresholdFormValues) => settingsApi.updateThresholds(values),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['settings', 'runtime'] });
      pushToast({ title: 'QA thresholds updated', variant: 'success' });
    },
  });

  return (
    <div className="max-w-4xl space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          Settings &amp; verified knowledge
        </h1>
        <p className="mt-1 text-sm text-stone-600">
          Manage your profile, inspect long-term workspace claims, and configure QA thresholds.
        </p>
      </header>

      {/* Tab Bar */}
      <div className="flex flex-wrap gap-2 border-b border-stone-200 pb-3" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'profile'}
          onClick={() => setActiveTab('profile')}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer ${
            activeTab === 'profile'
              ? 'bg-stone-900 text-white'
              : 'bg-white border border-stone-200 text-stone-700 hover:bg-stone-50'
          }`}
        >
          <UserCog className="h-3.5 w-3.5" />
          Profile &amp; Workspace
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'knowledge'}
          onClick={() => setActiveTab('knowledge')}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer ${
            activeTab === 'knowledge'
              ? 'bg-stone-900 text-white'
              : 'bg-white border border-stone-200 text-stone-700 hover:bg-stone-50'
          }`}
        >
          <BrainCircuit className="h-3.5 w-3.5" />
          Long-Term Knowledge
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'admin'}
          onClick={() => setActiveTab('admin')}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer ${
            activeTab === 'admin'
              ? 'bg-stone-900 text-white'
              : 'bg-white border border-stone-200 text-stone-700 hover:bg-stone-50'
          }`}
        >
          <Sliders className="h-3.5 w-3.5" />
          Runtime &amp; Thresholds
        </button>
      </div>

      {/* Tab 1: Profile */}
      {activeTab === 'profile' && (
        <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <p className="text-xs font-medium text-stone-500">Email</p>
              <p className="mt-1 text-sm font-medium text-stone-900">{user?.email}</p>
            </div>
            <div>
              <p className="text-xs font-medium text-stone-500">Role</p>
              <p className="mt-1 text-sm font-medium capitalize text-stone-900">{user?.role}</p>
            </div>
          </div>

          <div className="max-w-sm space-y-2">
            <label htmlFor="profile-fullname" className="block text-xs font-medium text-stone-700">
              Display name
            </label>
            <div className="flex gap-2">
              <input
                id="profile-fullname"
                type="text"
                value={fullNameInput}
                onChange={(e) => setFullNameInput(e.target.value)}
                className="flex-1 rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900"
              />
              <button
                type="button"
                disabled={profileMutation.isPending || fullNameInput.trim().length < 2}
                onClick={() => profileMutation.mutate()}
                className="rounded-lg bg-teal-700 px-3.5 py-2 text-xs font-medium text-white hover:bg-teal-800 disabled:opacity-50 cursor-pointer"
              >
                Save
              </button>
            </div>
          </div>

          {workspaces.length > 0 && (
            <div className="border-t border-stone-100 pt-4 space-y-2">
              <p className="text-xs font-medium text-stone-700">Workspace memberships</p>
              <div className="space-y-1.5">
                {workspaces.map((ws) => (
                  <div
                    key={ws.id}
                    className="flex items-center justify-between rounded-lg border border-stone-200 px-3 py-2 text-xs"
                  >
                    <div>
                      <span className="font-medium text-stone-900">{ws.name}</span>
                      <span className="ml-2 text-stone-500">({ws.workspace_role})</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setActiveWorkspace(ws.id)}
                      className={`rounded px-2.5 py-1 font-medium cursor-pointer ${
                        activeWorkspace?.id === ws.id
                          ? 'bg-teal-700 text-white'
                          : 'border border-stone-300 text-stone-700 hover:bg-stone-50'
                      }`}
                    >
                      {activeWorkspace?.id === ws.id ? 'Active' : 'Switch'}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      {/* Tab 2: Long-Term Knowledge */}
      {activeTab === 'knowledge' && (
        <section className="space-y-4">
          <div className="flex flex-col sm:flex-row gap-3">
            <input
              type="search"
              value={knowledgeQueryText}
              onChange={(e) => setKnowledgeQueryText(e.target.value)}
              placeholder="Search verified claims or topics..."
              className="flex-1 rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900"
            />
            <select
              aria-label="Knowledge status"
              value={knowledgeStatus}
              onChange={(e) => setKnowledgeStatus(e.target.value as KnowledgeStatus | '')}
              className="rounded-lg border border-stone-300 bg-white px-3 py-2 text-xs text-stone-800"
            >
              <option value="active">Active claims</option>
              <option value="superseded">Superseded</option>
              <option value="archived">Archived</option>
              <option value="">All statuses</option>
            </select>
          </div>

          {knowledgeListQuery.isLoading ? (
            <PageSkeleton />
          ) : knowledgeListQuery.isError ? (
            <ErrorBanner
              error={knowledgeListQuery.error}
              fallbackMessage="Failed to load verified knowledge entries"
            />
          ) : (knowledgeListQuery.data?.items ?? []).length === 0 ? (
            <EmptyState
              icon={<BrainCircuit className="h-6 w-6 text-stone-400" />}
              title="No verified claims found"
              description="Approved research sessions promote verified claims into workspace memory."
            />
          ) : (
            <div className="space-y-3">
              {(knowledgeListQuery.data?.items ?? []).map((entry) => {
                const isEditing = editingEntry?.id === entry.id;
                return (
                  <div
                    key={entry.id}
                    className="rounded-xl border border-stone-200 bg-white p-4 space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-stone-100 px-2 py-0.5 text-xs font-medium text-stone-700">
                          {entry.topic}
                        </span>
                        <StatusBadge status={entry.status} />
                        <span className="text-xs text-stone-500">
                          Confidence {(entry.confidence_score * 100).toFixed(0)}%
                        </span>
                      </div>

                      <RoleGate allowedRoles={['reviewer', 'admin']}>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingEntry(entry);
                              setEditTopic(entry.topic);
                              setEditClaimText(entry.claim_text);
                            }}
                            className="text-xs font-medium text-teal-700 hover:underline cursor-pointer"
                          >
                            Edit
                          </button>
                          {entry.status === 'active' && (
                            <button
                              type="button"
                              onClick={() =>
                                updateKnowledgeMutation.mutate({
                                  id: entry.id,
                                  payload: { status: 'archived' },
                                })
                              }
                              className="inline-flex items-center gap-1 text-xs font-medium text-stone-600 hover:text-rose-700 cursor-pointer"
                            >
                              <Archive className="h-3 w-3" />
                              Archive
                            </button>
                          )}
                        </div>
                      </RoleGate>
                    </div>

                    {isEditing ? (
                      <div className="space-y-2 pt-2">
                        <input
                          type="text"
                          value={editTopic}
                          onChange={(e) => setEditTopic(e.target.value)}
                          className="w-full rounded border border-stone-300 px-2.5 py-1.5 text-xs"
                        />
                        <textarea
                          rows={2}
                          value={editClaimText}
                          onChange={(e) => setEditClaimText(e.target.value)}
                          className="w-full rounded border border-stone-300 px-2.5 py-1.5 text-sm"
                        />
                        <div className="flex gap-2">
                          <button
                            type="button"
                            onClick={() =>
                              updateKnowledgeMutation.mutate({
                                id: entry.id,
                                payload: { topic: editTopic, claim_text: editClaimText },
                              })
                            }
                            className="inline-flex items-center gap-1 rounded bg-teal-700 px-3 py-1.5 text-xs font-medium text-white cursor-pointer"
                          >
                            <Check className="h-3 w-3" /> Save
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingEntry(null)}
                            className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-700 cursor-pointer"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm text-stone-800">{entry.claim_text}</p>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      {/* Tab 3: Admin Runtime & Thresholds */}
      {activeTab === 'admin' && (
        <RoleGate
          allowedRoles={['admin']}
          fallback={
            <div className="flex items-start gap-2.5 rounded-xl border border-stone-200 bg-white p-5 text-sm text-stone-700">
              <ShieldAlert className="h-5 w-5 text-stone-500 shrink-0 mt-0.5" />
              <div>
                <p className="font-semibold text-stone-900">Administrator access required</p>
                <p className="mt-1 text-xs text-stone-600">
                  Runtime configuration and QA scoring thresholds can only be viewed or modified by
                  workspace administrators.
                </p>
              </div>
            </div>
          }
        >
          {runtimeQuery.isLoading ? (
            <PageSkeleton />
          ) : runtimeQuery.isError ? (
            <ErrorBanner
              error={runtimeQuery.error}
              fallbackMessage="Unable to load runtime configuration"
            />
          ) : (
            <div className="space-y-5">
              {runtimeQuery.data && (
                <section className="rounded-xl border border-stone-200 bg-white p-5">
                  <h2 className="text-sm font-semibold text-stone-900 mb-3">
                    Active runtime profile
                  </h2>
                  <dl className="grid gap-3 sm:grid-cols-3 text-xs">
                    <div>
                      <dt className="text-stone-500">Provider</dt>
                      <dd className="mt-0.5 font-mono font-semibold text-stone-900">
                        {runtimeQuery.data.llm_provider}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-stone-500">Ollama default model</dt>
                      <dd className="mt-0.5 font-mono text-stone-800">
                        {runtimeQuery.data.ollama_default_model}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-stone-500">Cloud LLM w/ private docs</dt>
                      <dd className="mt-0.5 font-medium text-stone-800">
                        {runtimeQuery.data.allow_cloud_llm_with_private_docs
                          ? 'Allowed'
                          : 'Blocked'}
                      </dd>
                    </div>
                  </dl>
                </section>
              )}

              <form
                onSubmit={thresholdForm.handleSubmit((vals) => thresholdMutation.mutate(vals))}
                className="rounded-xl border border-stone-200 bg-white p-5 space-y-4"
              >
                <h2 className="text-sm font-semibold text-stone-900">
                  QA evaluation &amp; loop overrides
                </h2>

                {thresholdMutation.isError && (
                  <ErrorBanner
                    error={thresholdMutation.error}
                    fallbackMessage="Failed to update runtime thresholds"
                  />
                )}

                <div className="grid gap-4 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="min-grounding"
                      className="block text-xs font-medium text-stone-700 mb-1"
                    >
                      Min grounding score (0–1)
                    </label>
                    <input
                      id="min-grounding"
                      type="number"
                      step="0.05"
                      {...thresholdForm.register('eval_min_grounding_score')}
                      className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="min-overall"
                      className="block text-xs font-medium text-stone-700 mb-1"
                    >
                      Min overall score (0–1)
                    </label>
                    <input
                      id="min-overall"
                      type="number"
                      step="0.05"
                      {...thresholdForm.register('eval_min_overall_score')}
                      className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="max-self-corrections"
                      className="block text-xs font-medium text-stone-700 mb-1"
                    >
                      Max self-correction iterations
                    </label>
                    <input
                      id="max-self-corrections"
                      type="number"
                      {...thresholdForm.register('max_self_correction_iterations')}
                      className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="max-hitl-revisions"
                      className="block text-xs font-medium text-stone-700 mb-1"
                    >
                      Max HITL revisions
                    </label>
                    <input
                      id="max-hitl-revisions"
                      type="number"
                      {...thresholdForm.register('max_hitl_revisions')}
                      className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
                    />
                  </div>
                </div>

                <label className="inline-flex items-center gap-2 text-sm text-stone-700 cursor-pointer">
                  <input
                    type="checkbox"
                    {...thresholdForm.register('require_approval_for_export')}
                    className="rounded border-stone-300 text-teal-700"
                  />
                  Require reviewer approval before report export
                </label>

                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={thresholdMutation.isPending}
                    className="rounded-lg bg-stone-900 px-4 py-2 text-xs font-medium text-white hover:bg-stone-800 disabled:opacity-50 cursor-pointer"
                  >
                    Apply threshold overrides
                  </button>
                </div>
              </form>
            </div>
          )}
        </RoleGate>
      )}
    </div>
  );
}
