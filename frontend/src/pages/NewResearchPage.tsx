import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, FileCheck2, Loader2, Play } from 'lucide-react';
import { documentsApi, runsApi } from '../api/endpoints';
import { useAuth } from '../contexts/AuthContext';
import { useToast } from '../contexts/ToastContext';
import { FileDropzone } from '../components/FileDropzone';
import { ErrorBanner } from '../components/FeedbackStates';
import { StatusBadge } from '../components/StatusBadge';
import type { DocumentResponse } from '../types/api';

const createRunSchema = z.object({
  title: z
    .string()
    .trim()
    .min(3, 'Title must be at least 3 characters')
    .max(255, 'Title must be 255 characters or fewer'),
  prompt: z
    .string()
    .trim()
    .min(10, 'Research prompt must be at least 10 characters')
    .max(10000, 'Research prompt must be 10,000 characters or fewer'),
  execution_mode: z.enum(['supervised', 'autonomous']),
  research_depth: z.enum(['standard', 'deep']),
  llm_provider: z.enum(['default', 'ollama', 'groq']),
  allow_external_search: z.boolean(),
  allow_workspace_rag_fallback: z.boolean(),
});

type CreateRunFormValues = z.infer<typeof createRunSchema>;

export function NewResearchPage() {
  const { activeWorkspace } = useAuth();
  const { pushToast } = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [submitError, setSubmitError] = useState<unknown>(null);

  const docsQuery = useQuery({
    queryKey: ['documents', 'picker', activeWorkspace?.id],
    queryFn: () => documentsApi.list({ only_latest: true, page: 1, page_size: 50 }),
    enabled: Boolean(activeWorkspace?.id),
  });

  const form = useForm<CreateRunFormValues>({
    resolver: zodResolver(createRunSchema),
    defaultValues: {
      title: '',
      prompt: '',
      execution_mode: 'supervised',
      research_depth: 'standard',
      llm_provider: 'default',
      allow_external_search: true,
      allow_workspace_rag_fallback: true,
    },
  });

  const watchProvider = form.watch('llm_provider');
  const availableDocs = docsQuery.data?.items ?? [];

  const toggleDoc = (docId: string) => {
    setSelectedDocIds((prev) =>
      prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId],
    );
  };

  const handleUploaded = (doc: DocumentResponse) => {
    queryClient.invalidateQueries({ queryKey: ['documents'] });
    setSelectedDocIds((prev) => (prev.includes(doc.id) ? prev : [doc.id, ...prev]));
  };

  const selectedPrivateDocs = availableDocs.filter(
    (doc) => selectedDocIds.includes(doc.id) && doc.visibility === 'private',
  );

  const onSubmit = form.handleSubmit(async (values) => {
    setSubmitError(null);
    try {
      const created = await runsApi.create({
        ...values,
        attached_document_ids: selectedDocIds,
      });
      queryClient.invalidateQueries({ queryKey: ['runs'] });
      pushToast({
        title: 'Research session queued',
        message: `"${created.title}" is starting.`,
        variant: 'success',
      });
      navigate(`/runs/${created.session_id}`);
    } catch (err) {
      setSubmitError(err);
    }
  });

  return (
    <div className="max-w-4xl space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">
          Launch research investigation
        </h1>
        <p className="mt-1 text-sm text-stone-600">
          Define the research question, attach workspace or private documents, and configure review
          gates.
        </p>
      </header>

      {submitError ? (
        <ErrorBanner error={submitError} fallbackMessage="Failed to create research session" />
      ) : null}

      <form onSubmit={onSubmit} className="space-y-6" noValidate>
        {/* Core Prompt Card */}
        <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-4">
          <div>
            <label htmlFor="run-title" className="block text-xs font-medium text-stone-700 mb-1">
              Investigation title
            </label>
            <input
              id="run-title"
              type="text"
              {...form.register('title')}
              placeholder="e.g., Q4 enterprise RAG latency and grounding trade-offs"
              className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-teal-600 focus:outline-none"
            />
            {form.formState.errors.title && (
              <p className="mt-1 text-xs text-rose-700">{form.formState.errors.title.message}</p>
            )}
          </div>

          <div>
            <label htmlFor="run-prompt" className="block text-xs font-medium text-stone-700 mb-1">
              Research prompt &amp; evaluation criteria
            </label>
            <textarea
              id="run-prompt"
              rows={5}
              {...form.register('prompt')}
              placeholder="Specify the questions to answer, systems to compare, and evidence constraints..."
              className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-teal-600 focus:outline-none"
            />
            {form.formState.errors.prompt && (
              <p className="mt-1 text-xs text-rose-700">{form.formState.errors.prompt.message}</p>
            )}
          </div>
        </section>

        {/* Execution Configuration */}
        <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-4">
          <h2 className="text-sm font-semibold text-stone-900">Execution &amp; model controls</h2>

          <div className="grid gap-4 sm:grid-cols-3">
            <div>
              <label
                htmlFor="execution-mode"
                className="block text-xs font-medium text-stone-700 mb-1"
              >
                Execution mode
              </label>
              <select
                id="execution-mode"
                {...form.register('execution_mode')}
                className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900"
              >
                <option value="supervised">Supervised (HITL gates)</option>
                <option value="autonomous">Autonomous (end-to-end)</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="research-depth"
                className="block text-xs font-medium text-stone-700 mb-1"
              >
                Research depth
              </label>
              <select
                id="research-depth"
                {...form.register('research_depth')}
                className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900"
              >
                <option value="standard">Standard</option>
                <option value="deep">Deep multi-track</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="llm-provider"
                className="block text-xs font-medium text-stone-700 mb-1"
              >
                LLM provider override
              </label>
              <select
                id="llm-provider"
                {...form.register('llm_provider')}
                className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900"
              >
                <option value="default">System default</option>
                <option value="ollama">Ollama (Local private)</option>
                <option value="groq">Groq (Cloud fast)</option>
              </select>
            </div>
          </div>

          <div className="flex flex-wrap gap-6 pt-1">
            <label className="inline-flex items-center gap-2 text-sm text-stone-700 cursor-pointer">
              <input
                type="checkbox"
                {...form.register('allow_external_search')}
                className="rounded border-stone-300 text-teal-700 focus:ring-teal-600"
              />
              Allow external web search
            </label>
            <label className="inline-flex items-center gap-2 text-sm text-stone-700 cursor-pointer">
              <input
                type="checkbox"
                {...form.register('allow_workspace_rag_fallback')}
                className="rounded border-stone-300 text-teal-700 focus:ring-teal-600"
              />
              Allow workspace RAG fallback
            </label>
          </div>
        </section>

        {/* Grounding Corpus Selection + Inline Dropzone */}
        <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-stone-900">Source documents</h2>
              <p className="text-xs text-stone-500">
                Attach existing documents or upload a new file to ground this session.
              </p>
            </div>
            <span className="text-xs font-medium text-stone-600">
              {selectedDocIds.length} attached
            </span>
          </div>

          <FileDropzone visibility="workspace" onUploaded={handleUploaded} />

          {selectedPrivateDocs.length > 0 && watchProvider === 'groq' && (
            <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900">
              <AlertTriangle className="h-4 w-4 text-amber-700 shrink-0 mt-0.5" />
              <span>
                You selected a private document alongside the Groq cloud provider. Depending on
                workspace policy, private documents may require Ollama.
              </span>
            </div>
          )}

          {availableDocs.length > 0 && (
            <div className="divide-y divide-stone-100 rounded-lg border border-stone-200 max-h-64 overflow-y-auto">
              {availableDocs.map((doc) => {
                const checked = selectedDocIds.includes(doc.id);
                return (
                  <label
                    key={doc.id}
                    className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-sm hover:bg-stone-50 cursor-pointer"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleDoc(doc.id)}
                        className="rounded border-stone-300 text-teal-700 focus:ring-teal-600"
                      />
                      <FileCheck2 className="h-4 w-4 text-stone-400 shrink-0" />
                      <span className="truncate font-medium text-stone-800">{doc.filename}</span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="text-xs text-stone-500 capitalize">{doc.visibility}</span>
                      <StatusBadge status={doc.status} />
                    </div>
                  </label>
                );
              })}
            </div>
          )}
        </section>

        <div className="flex items-center justify-end gap-3">
          <button
            type="button"
            onClick={() => navigate(-1)}
            className="rounded-lg border border-stone-300 bg-white px-4 py-2.5 text-sm font-medium text-stone-700 hover:bg-stone-50 cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={form.formState.isSubmitting}
            className="inline-flex items-center gap-2 rounded-lg bg-teal-700 px-5 py-2.5 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-60 cursor-pointer"
          >
            {form.formState.isSubmitting ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Play className="h-4 w-4" />
            )}
            Start research run
          </button>
        </div>
      </form>
    </div>
  );
}
