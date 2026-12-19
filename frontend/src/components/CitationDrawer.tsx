import { ExternalLink, FileText, Globe, Lightbulb, X } from 'lucide-react';
import type { CitationSummary } from '../types/api';

export interface ActiveCitationView {
  citationCode: string;
  title: string;
  sourceType: string;
  excerpt: string;
  externalUrl?: string | null;
  locationMeta?: Record<string, unknown>;
  retrievedAt?: string;
}

export function CitationDrawer({
  citation,
  onClose,
}: {
  citation: ActiveCitationView | null;
  onClose: () => void;
}) {
  if (!citation) return null;

  const icon =
    citation.sourceType === 'web' ? (
      <Globe className="h-4 w-4 text-[#1D4ED8]" />
    ) : citation.sourceType === 'knowledge' ? (
      <Lightbulb className="h-4 w-4 text-[#047857]" />
    ) : (
      <FileText className="h-4 w-4 text-[#475467]" />
    );

  const pageNo = citation.locationMeta?.page_number;
  const sectionHeading = citation.locationMeta?.section_heading;
  const versionNo = citation.locationMeta?.version_number;

  return (
    <aside
      aria-label="Citation Inspector"
      className="fixed inset-y-0 right-0 z-50 flex w-full max-w-[420px] flex-col border-l border-[#E4E7EC] bg-white shadow-xl"
    >
      <div className="flex h-14 items-center justify-between border-b border-[#E4E7EC] px-4">
        <div className="flex items-center gap-2">
          {icon}
          <span className="font-mono text-sm font-semibold text-[#101828]">
            [{citation.citationCode}]
          </span>
          <span className="rounded bg-[#F0F2F6] px-1.5 py-0.5 text-xs text-[#475467]">
            {citation.sourceType}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close citation drawer"
          className="rounded p-1 text-[#475467] hover:bg-[#F0F2F6] hover:text-[#101828]"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-4 text-sm">
        <div>
          <p className="text-xs font-medium text-[#475467]">Source Title</p>
          <p className="mt-1 font-semibold text-[#101828]">{citation.title}</p>
        </div>

        {(pageNo !== undefined || sectionHeading || versionNo !== undefined) && (
          <div className="rounded-md border border-[#E4E7EC] bg-[#F7F8FA] p-3 text-xs text-[#475467]">
            {versionNo !== undefined ? <p>Document version: v{String(versionNo)}</p> : null}
            {pageNo !== undefined && pageNo !== null ? <p>Page: {String(pageNo)}</p> : null}
            {sectionHeading ? <p>Section: {String(sectionHeading)}</p> : null}
          </div>
        )}

        {citation.externalUrl ? (
          <a
            href={citation.externalUrl}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-[#1D4ED8] hover:underline"
          >
            <ExternalLink className="h-3.5 w-3.5" />
            <span>Open source URL</span>
          </a>
        ) : null}

        <div>
          <p className="text-xs font-medium text-[#475467]">Verbatim Excerpt</p>
          <blockquote className="mt-1.5 rounded-md border border-[#E4E7EC] bg-[#F7F8FA] p-3 text-xs leading-relaxed text-[#101828]">
            {citation.excerpt}
          </blockquote>
        </div>

        {citation.retrievedAt ? (
          <p className="text-xs text-[#475467]">
            Retrieved: {new Date(citation.retrievedAt).toLocaleString()}
          </p>
        ) : null}
      </div>
    </aside>
  );
}

export function resolveCitationFromReport(
  code: string,
  dbCitations: CitationSummary[],
  payloadCitations: Array<{
    citation_id: string;
    source_type: string;
    source_ref: string;
    title: string;
    excerpt: string;
    location?: string | null;
  }> = [],
): ActiveCitationView {
  const dbMatch = dbCitations.find((c) => c.citation_code === code);
  if (dbMatch) {
    return {
      citationCode: dbMatch.citation_code,
      title: dbMatch.title,
      sourceType: dbMatch.source_type,
      excerpt: dbMatch.excerpt,
      externalUrl: dbMatch.external_url,
      locationMeta: dbMatch.location_meta,
      retrievedAt: dbMatch.retrieved_at,
    };
  }
  const payloadMatch = payloadCitations.find((c) => c.citation_id === code);
  if (payloadMatch) {
    return {
      citationCode: payloadMatch.citation_id,
      title: payloadMatch.title,
      sourceType: payloadMatch.source_type,
      excerpt: payloadMatch.excerpt,
      externalUrl: payloadMatch.source_ref.startsWith('http') ? payloadMatch.source_ref : null,
      locationMeta: payloadMatch.location ? { section_heading: payloadMatch.location } : {},
    };
  }
  return {
    citationCode: code,
    title: 'Citation details unavailable',
    sourceType: 'document',
    excerpt: 'No detailed excerpt was recorded for this citation code.',
  };
}
