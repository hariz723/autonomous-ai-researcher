import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FileText, Search, Trash2 } from 'lucide-react';
import { documentsApi } from '../api/endpoints';
import { useAuth } from '../contexts/AuthContext';
import { useToast } from '../contexts/ToastContext';
import { FileDropzone } from '../components/FileDropzone';
import { StatusBadge } from '../components/StatusBadge';
import { EmptyState, ErrorBanner, PageSkeleton } from '../components/FeedbackStates';
import type { DocumentStatus, DocumentVisibility } from '../types/api';

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function DocumentLibraryPage() {
  const { activeWorkspace } = useAuth();
  const { pushToast } = useToast();
  const queryClient = useQueryClient();

  const [uploadVisibility, setUploadVisibility] = useState<DocumentVisibility>('workspace');
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<DocumentStatus | ''>('');
  const [onlyLatest, setOnlyLatest] = useState(true);
  const [page, setPage] = useState(1);

  const docsQuery = useQuery({
    queryKey: [
      'documents',
      'library',
      activeWorkspace?.id,
      search,
      statusFilter,
      onlyLatest,
      page,
    ],
    queryFn: () =>
      documentsApi.list({
        search: search.trim() || undefined,
        status: statusFilter || undefined,
        only_latest: onlyLatest,
        page,
        page_size: 20,
      }),
    enabled: Boolean(activeWorkspace?.id),
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      const hasPending = items.some(
        (d) => d.status === 'uploaded' || d.status === 'processing',
      );
      return hasPending ? 4000 : false;
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (documentId: string) => documentsApi.delete(documentId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['documents'] });
      pushToast({ title: 'Document deleted', variant: 'info' });
    },
    onError: (err) => {
      pushToast({
        title: 'Delete failed',
        message: err instanceof Error ? err.message : 'Unable to delete document',
        variant: 'error',
      });
    },
  });

  const documents = docsQuery.data?.items ?? [];
  const total = docsQuery.data?.total ?? 0;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-stone-900">Document library</h1>
        <p className="mt-1 text-sm text-stone-600">
          Upload PDF, Word, Markdown, or text briefs for semantic chunking, deduplication, and
          citation grounding.
        </p>
      </header>

      {/* Upload Section */}
      <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-4">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold text-stone-900">Ingest source document</h2>
            <p className="text-xs text-stone-500">
              Private documents stay isolated from cloud LLMs when workspace privacy policy
              forbids it.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <label htmlFor="upload-visibility" className="text-xs font-medium text-stone-700">
              Visibility:
            </label>
            <select
              id="upload-visibility"
              value={uploadVisibility}
              onChange={(e) => setUploadVisibility(e.target.value as DocumentVisibility)}
              className="rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-xs text-stone-800"
            >
              <option value="workspace">Workspace shared</option>
              <option value="private">Private (uploader only)</option>
            </select>
          </div>
        </div>

        <FileDropzone
          visibility={uploadVisibility}
          onUploaded={() => queryClient.invalidateQueries({ queryKey: ['documents'] })}
        />
      </section>

      {/* Filters */}
      <section className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative flex-1 max-w-sm">
          <Search className="h-4 w-4 text-stone-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="search"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
            placeholder="Filter by filename..."
            className="w-full rounded-lg border border-stone-300 bg-white pl-9 pr-3 py-2 text-sm text-stone-900"
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value as DocumentStatus | '');
              setPage(1);
            }}
            className="rounded-lg border border-stone-300 bg-white px-3 py-2 text-xs text-stone-800"
          >
            <option value="">All statuses</option>
            <option value="indexed">Indexed</option>
            <option value="processing">Processing</option>
            <option value="uploaded">Uploaded</option>
            <option value="failed">Failed</option>
          </select>

          <label className="inline-flex items-center gap-2 text-xs font-medium text-stone-700 cursor-pointer">
            <input
              type="checkbox"
              checked={onlyLatest}
              onChange={(e) => {
                setOnlyLatest(e.target.checked);
                setPage(1);
              }}
              className="rounded border-stone-300 text-teal-700"
            />
            Latest versions only
          </label>
        </div>
      </section>

      {docsQuery.isError && (
        <ErrorBanner error={docsQuery.error} fallbackMessage="Failed to load workspace documents" />
      )}

      {docsQuery.isLoading ? (
        <PageSkeleton />
      ) : documents.length === 0 ? (
        <EmptyState
          icon={<FileText className="h-6 w-6 text-stone-400" />}
          title="No matching documents"
          description="Upload a document above or broaden your search and status filters."
        />
      ) : (
        <section className="rounded-xl border border-stone-200 bg-white overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-stone-200 bg-stone-50 text-xs font-medium text-stone-500">
                <tr>
                  <th className="px-5 py-3">Filename</th>
                  <th className="px-4 py-3">Visibility</th>
                  <th className="px-4 py-3">Version</th>
                  <th className="px-4 py-3">Chunks</th>
                  <th className="px-4 py-3">Size</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-5 py-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-stone-100">
                {documents.map((doc) => (
                  <tr key={doc.id} className="hover:bg-stone-50/70">
                    <td className="px-5 py-3">
                      <p className="font-medium text-stone-900">{doc.filename}</p>
                      {doc.error_message && (
                        <p className="text-xs text-rose-700 mt-0.5">{doc.error_message}</p>
                      )}
                    </td>
                    <td className="px-4 py-3 text-xs capitalize text-stone-600">{doc.visibility}</td>
                    <td className="px-4 py-3 text-xs font-mono text-stone-600">
                      v{doc.version_number}
                      {doc.is_latest ? ' (latest)' : ''}
                    </td>
                    <td className="px-4 py-3 text-xs text-stone-600">{doc.chunk_count}</td>
                    <td className="px-4 py-3 text-xs text-stone-600">
                      {formatBytes(doc.file_size_bytes)}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={doc.status} />
                    </td>
                    <td className="px-5 py-3 text-right">
                      <button
                        type="button"
                        aria-label={`Delete ${doc.filename}`}
                        onClick={() => deleteMutation.mutate(doc.id)}
                        disabled={deleteMutation.isPending}
                        className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50 cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between border-t border-stone-200 px-5 py-3 text-xs text-stone-600">
            <span>
              Showing {documents.length} of {total} documents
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
                disabled={!docsQuery.data?.has_next}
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
