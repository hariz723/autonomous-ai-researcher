import React from 'react';

const CITATION_REGEX = /\[(C-[A-Za-z0-9_-]+)\]/g;

function renderInlineWithCitations(
  text: string,
  onSelectCitation: (citationCode: string) => void,
  knownCodes: Set<string>,
): React.ReactNode[] {
  const parts: React.ReactNode[] = [];
  let lastIdx = 0;
  let match: RegExpExecArray | null;
  CITATION_REGEX.lastIndex = 0;

  while ((match = CITATION_REGEX.exec(text)) !== null) {
    if (match.index > lastIdx) {
      parts.push(text.slice(lastIdx, match.index));
    }
    const code = match[1];
    const isKnown = knownCodes.size === 0 || knownCodes.has(code);
    parts.push(
      <button
        key={`${code}-${match.index}`}
        type="button"
        onClick={() => onSelectCitation(code)}
        className={`mx-0.5 inline-flex items-center rounded border px-1.5 py-0.2 font-mono text-xs font-medium transition-colors ${
          isKnown
            ? 'border-[#BFDBFE] bg-[#EFF6FF] text-[#1D4ED8] hover:bg-[#DBEAFE]'
            : 'border-[#E4E7EC] bg-[#F2F4F7] text-[#475467]'
        }`}
      >
        [{code}]
      </button>,
    );
    lastIdx = match.index + match[0].length;
  }

  if (lastIdx < text.length) {
    parts.push(text.slice(lastIdx));
  }
  return parts;
}

export function MarkdownReportRenderer({
  content,
  knownCitationCodes = [],
  onSelectCitation,
}: {
  content: string;
  knownCitationCodes?: string[];
  onSelectCitation: (citationCode: string) => void;
}) {
  const knownSet = new Set(knownCitationCodes);
  const lines = content.split(/\r?\n/);
  const nodes: React.ReactNode[] = [];

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Code block
    if (trimmed.startsWith('```')) {
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i]);
        i += 1;
      }
      i += 1;
      nodes.push(
        <pre
          key={`code-${i}`}
          className="my-3 overflow-x-auto rounded-md border border-[#E4E7EC] bg-[#F7F8FA] p-3 font-mono text-xs text-[#101828]"
        >
          <code>{codeLines.join('\n')}</code>
        </pre>,
      );
      continue;
    }

    // Markdown table
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      const tableRows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith('|')) {
        const rowCells = lines[i]
          .trim()
          .slice(1, -1)
          .split('|')
          .map((c) => c.trim());
        const isSeparator = rowCells.every((c) => /^:?-{2,}:?$/.test(c));
        if (!isSeparator) {
          tableRows.push(rowCells);
        }
        i += 1;
      }
      if (tableRows.length > 0) {
        const [header, ...body] = tableRows;
        nodes.push(
          <div key={`tbl-${i}`} className="my-4 overflow-x-auto rounded-md border border-[#E4E7EC]">
            <table className="min-w-full divide-y divide-[#E4E7EC] text-left text-xs">
              <thead className="bg-[#F7F8FA]">
                <tr>
                  {header.map((h, hIdx) => (
                    <th key={hIdx} className="px-3 py-2 font-semibold text-[#101828]">
                      {renderInlineWithCitations(h, onSelectCitation, knownSet)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E4E7EC] bg-white">
                {body.map((r, rIdx) => (
                  <tr key={rIdx}>
                    {r.map((cell, cIdx) => (
                      <td key={cIdx} className="px-3 py-2 text-[#475467]">
                        {renderInlineWithCitations(cell, onSelectCitation, knownSet)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>,
        );
      }
      continue;
    }

    // Headings
    if (trimmed.startsWith('### ')) {
      nodes.push(
        <h3 key={`h3-${i}`} className="mt-5 mb-2 text-base font-semibold text-[#101828]">
          {renderInlineWithCitations(trimmed.slice(4), onSelectCitation, knownSet)}
        </h3>,
      );
      i += 1;
      continue;
    }
    if (trimmed.startsWith('## ')) {
      nodes.push(
        <h2 key={`h2-${i}`} className="mt-6 mb-2 text-lg font-semibold text-[#101828]">
          {renderInlineWithCitations(trimmed.slice(3), onSelectCitation, knownSet)}
        </h2>,
      );
      i += 1;
      continue;
    }
    if (trimmed.startsWith('# ')) {
      nodes.push(
        <h1 key={`h1-${i}`} className="mb-3 text-xl font-bold text-[#101828]">
          {renderInlineWithCitations(trimmed.slice(2), onSelectCitation, knownSet)}
        </h1>,
      );
      i += 1;
      continue;
    }

    // Bullet lists
    if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
      const items: string[] = [];
      while (
        i < lines.length &&
        (lines[i].trim().startsWith('- ') || lines[i].trim().startsWith('* '))
      ) {
        items.push(lines[i].trim().slice(2));
        i += 1;
      }
      nodes.push(
        <ul key={`ul-${i}`} className="my-2 list-disc space-y-1 pl-5 text-sm leading-6 text-[#101828]">
          {items.map((item, idx) => (
            <li key={idx}>{renderInlineWithCitations(item, onSelectCitation, knownSet)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    // Paragraph
    nodes.push(
      <p key={`p-${i}`} className="my-2.5 max-w-[75ch] text-sm leading-6 text-[#101828]">
        {renderInlineWithCitations(trimmed, onSelectCitation, knownSet)}
      </p>,
    );
    i += 1;
  }

  return <div>{nodes}</div>;
}
