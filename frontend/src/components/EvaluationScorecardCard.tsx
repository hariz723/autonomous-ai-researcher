import { StatusBadge } from './StatusBadge';
import type { EvaluationSummary } from '../types/api';

function ScoreBar({ label, value }: { label: string; value: number }) {
  const pct = Math.max(0, Math.min(100, Math.round(value * 100)));
  const barColor =
    pct >= 80 ? 'bg-[#047857]' : pct >= 65 ? 'bg-[#B45309]' : 'bg-[#B91C1C]';

  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-xs">
        <span className="font-medium text-[#475467]">{label}</span>
        <span className="font-mono font-semibold text-[#101828] tabular-nums">{pct}%</span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-[#F0F2F6]">
        <div className={`h-full rounded-full ${barColor}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export function EvaluationScorecardCard({
  evaluations,
}: {
  evaluations: EvaluationSummary[];
}) {
  if (evaluations.length === 0) {
    return (
      <div className="rounded-lg border border-[#E4E7EC] bg-white p-4">
        <h3 className="text-sm font-semibold text-[#101828]">QA Evaluation Scorecard</h3>
        <p className="mt-2 text-xs text-[#475467]">
          Automated quality scoring will appear once the draft report completes evaluation.
        </p>
      </div>
    );
  }

  const latest = evaluations[evaluations.length - 1];

  return (
    <div className="rounded-lg border border-[#E4E7EC] bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-[#101828]">
            QA Evaluation Scorecard (Iteration {latest.iteration_number})
          </h3>
          <p className="mt-0.5 font-mono text-xs text-[#475467] tabular-nums">
            Overall: {Math.round(latest.overall_score * 100)}%
          </p>
        </div>
        <StatusBadge status={latest.passed ? 'approved' : 'failed'} />
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <ScoreBar label="Grounding" value={latest.grounding_score} />
        <ScoreBar label="Completeness" value={latest.completeness_score} />
        <ScoreBar label="Consistency" value={latest.consistency_score} />
      </div>

      {Object.keys(latest.fact_check_summary || {}).length > 0 ? (
        <div className="mt-4 flex flex-wrap gap-2 border-t border-[#E4E7EC] pt-3 text-xs">
          {Object.entries(latest.fact_check_summary).map(([key, count]) => (
            <span
              key={key}
              className="rounded border border-[#E4E7EC] bg-[#F7F8FA] px-2 py-0.5 font-mono text-[#475467] tabular-nums"
            >
              {key}: {count}
            </span>
          ))}
        </div>
      ) : null}

      {latest.revision_instructions ? (
        <div className="mt-3 rounded-md border border-[#FDE68A] bg-[#FEF3C7] p-3 text-xs text-[#92400E]">
          <p className="font-semibold">QA Revision Feedback</p>
          <p className="mt-1">{latest.revision_instructions}</p>
        </div>
      ) : null}
    </div>
  );
}
