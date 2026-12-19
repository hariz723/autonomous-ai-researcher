import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertCircle, ArrowLeft, BookOpen, Download } from 'lucide-react';
import { reportsApi } from '../api/endpoints';
import { useToast } from '../contexts/ToastContext';
import { StatusBadge } from '../components/StatusBadge';
import { MarkdownReportRenderer } from '../components/MarkdownReportRenderer';
import {
  CitationDrawer,
  resolveCitationFromReport,
  type ActiveCitationView,
} from '../components/CitationDrawer';
import { ErrorBanner, PageSkeleton } from '../components/FeedbackStates';
import type { ReportExportFormat } from '../types/api';

const EXPORT_FORMATS: Array<{ format: ReportExportFormat; label: string }> = [
  { format: 'markdown', label: 'Markdown' },
  { format: 'json', label: 'JSON' },
  { format: 'pdf', label: 'PDF' },
  { format: 'docx', label: 'DOCX' },
];

export function ReportViewerPage() {
  const { reportId } = useParams<{ reportId: string }>();
  const { pushToast } = useToast();
  const [activeCitation, setActiveCitation] = useState<ActiveCitationView | null>(null);
  const [exportError, setExportError] = useState<unknown>(null);
  const [downloadingFormat, setDownloadingFormat] = useState<ReportExportFormat | null>(null);

  const reportQuery = useQuery({
    queryKey: ['report', reportId],
    queryFn: () => reportsApi.get(reportId!),
    enabled: Boolean(reportId),
  });

  const knownCodes = useMemo(() => {
    const codes = new Set<string>();
    for (const c of reportQuery.data?.citations ?? []) {
      codes.add(c.citation_code.toUpperCase());
    }
    for (const c of reportQuery.data?.structured_payload?.citations ?? []) {
      codes.add(c.citation_id.toUpperCase());
    }
    return codes;
  }, [reportQuery.data]);

  const handleSelectCitation = (code: string) => {
    if (!reportQuery.data) return;
    const resolved = resolveCitationFromReport(
      code,
      reportQuery.data.citations,
      reportQuery.data.structured_payload?.citations,
    );
    setActiveCitation(resolved);
  };

  const handleExport = async (format: ReportExportFormat) => {
    if (!reportId) return;
    setExportError(null);
    setDownloadingFormat(format);
    try {
      const { blob, filename } = await reportsApi.download(reportId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      pushToast({ title: `Exported ${format.toUpperCase()}`, variant: 'success' });
    } catch (err) {
      setExportError(err);
    } finally {
      setDownloadingFormat(null);
    }
  };

  if (reportQuery.isLoading) {
    return <PageSkeleton />;
  }

  if (reportQuery.isError || !reportQuery.data) {
    return (
      <ErrorBanner error={reportQuery.error} fallbackMessage="Could not load research report" />
    );
  }

  const report = reportQuery.data;
  const limitations = report.structured_payload?.limitations ?? [];

  return (
    <div className="max-w-5xl space-y-6">
      {/* Header & Exports */}
      <header className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="space-y-1.5">
          <Link
            to={`/runs/${report.session_id}`}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-teal-700 hover:underline"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to session monitor
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={report.approval_status} />
            <span className="text-xs font-mono text-stone-500">
              Report v{report.report_version}
            </span>
          </div>
          <h1 className="text-2xl sm:text-3xl font-semibold tracking-tight text-stone-900">
            {report.title}
          </h1>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {EXPORT_FORMATS.map(({ format, label }) => (
            <button
              key={format}
              type="button"
              disabled={downloadingFormat === format}
              onClick={() => handleExport(format)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-2 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50 cursor-pointer"
            >
              <Download className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </div>
      </header>

      {exportError ? (
        <ErrorBanner error={exportError} fallbackMessage="Report export is currently restricted" />
      ) : null}

      {/* Executive Summary */}
      <section className="rounded-xl border border-teal-200 bg-teal-50/40 p-5 space-y-2">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-teal-800">
          Executive summary
        </h2>
        <p className="text-sm leading-relaxed text-stone-800">{report.executive_summary}</p>
      </section>

      {/* Main Markdown Report with Interactive Citation Pills */}
      <article className="rounded-xl border border-stone-200 bg-white p-6 sm:p-8 shadow-xs">
        <MarkdownReportRenderer
          content={report.markdown_content}
          knownCitationCodes={Array.from(knownCodes)}
          onSelectCitation={handleSelectCitation}
        />
      </article>

      {/* Limitations & Uncertainty Gaps */}
      {limitations.length > 0 && (
        <section className="rounded-xl border border-amber-200 bg-amber-50/60 p-5 space-y-2">
          <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-amber-950">
            <AlertCircle className="h-4 w-4 text-amber-700" />
            Known limitations &amp; evidence gaps
          </h2>
          <ul className="list-disc pl-5 space-y-1 text-sm text-amber-950/90">
            {limitations.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        </section>
      )}

      {/* Citations Appendix */}
      <section className="rounded-xl border border-stone-200 bg-white p-5 space-y-3">
        <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-stone-900">
          <BookOpen className="h-4 w-4 text-teal-700" />
          Source citations ({report.citations.length})
        </h2>
        {report.citations.length === 0 ? (
          <p className="text-xs text-stone-500">No structured citations attached to this draft.</p>
        ) : (
          <div className="grid gap-2.5 sm:grid-cols-2">
            {report.citations.map((citation) => (
              <button
                key={citation.id}
                type="button"
                onClick={() => handleSelectCitation(citation.citation_code)}
                className="text-left rounded-lg border border-stone-200 bg-stone-50/60 p-3 hover:border-teal-400 hover:bg-teal-50/30 transition cursor-pointer"
              >
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span className="font-mono text-xs font-semibold text-teal-800">
                    [{citation.citation_code}]
                  </span>
                  <span className="text-[11px] uppercase tracking-wide text-stone-500">
                    {citation.source_type}
                  </span>
                </div>
                <p className="text-xs font-medium text-stone-900 line-clamp-1">{citation.title}</p>
                <p className="mt-1 text-xs text-stone-600 line-clamp-2">{citation.excerpt}</p>
              </button>
            ))}
          </div>
        )}
      </section>

      <CitationDrawer citation={activeCitation} onClose={() => setActiveCitation(null)} />
    </div>
  );
}
