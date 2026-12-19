import { Check, RefreshCw } from 'lucide-react';

const STAGES = [
  { key: 'planning', label: 'Planning' },
  { key: 'researching', label: 'Researching' },
  { key: 'analyzing', label: 'Analyzing' },
  { key: 'synthesizing', label: 'Synthesizing' },
  { key: 'evaluating', label: 'Evaluating' },
  { key: 'awaiting_approval', label: 'HITL Gate' },
  { key: 'completed', label: 'Done' },
] as const;

function resolveStageIndex(status: string): number {
  if (status === 'queued') return 0;
  if (status === 'self_correcting') return 4;
  if (status === 'finalizing') return 5;
  if (status === 'rejected' || status === 'failed' || status === 'cancelled') return 6;
  const idx = STAGES.findIndex((s) => s.key === status);
  return idx >= 0 ? idx : 0;
}

export function FlowProgressStepper({
  status,
  selfCorrectionCount = 0,
  maxSelfCorrections = 2,
}: {
  status: string;
  selfCorrectionCount?: number;
  maxSelfCorrections?: number;
}) {
  const activeIdx = resolveStageIndex(status);
  const isTerminalFail = status === 'failed' || status === 'rejected' || status === 'cancelled';

  return (
    <div className="rounded-lg border border-[#E4E7EC] bg-white p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-[#101828]">Execution Pipeline</h2>
        {selfCorrectionCount > 0 || status === 'self_correcting' ? (
          <span className="inline-flex items-center gap-1.5 rounded-md border border-[#DDD6FE] bg-[#F5F3FF] px-2 py-0.5 font-mono text-xs font-medium text-[#7C3AED] tabular-nums">
            <RefreshCw className="h-3 w-3" />
            Revision {selfCorrectionCount}/{maxSelfCorrections}
          </span>
        ) : null}
      </div>

      <div className="overflow-x-auto pb-1">
        <ol className="flex min-w-[640px] items-center justify-between gap-2">
          {STAGES.map((stage, idx) => {
            const isCompleted = idx < activeIdx || (status === 'completed' && idx === 6);
            const isCurrent = idx === activeIdx && status !== 'completed';
            return (
              <li key={stage.key} className="flex flex-1 items-center gap-2">
                <div className="flex items-center gap-2">
                  <span
                    className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-xs font-semibold tabular-nums ${
                      isCompleted
                        ? 'border-[#047857] bg-[#047857] text-white'
                        : isCurrent
                          ? isTerminalFail
                            ? 'border-[#B91C1C] bg-[#FEF2F2] text-[#B91C1C]'
                            : 'border-[#1D4ED8] bg-[#EFF6FF] text-[#1D4ED8]'
                          : 'border-[#E4E7EC] bg-[#F7F8FA] text-[#475467]'
                    }`}
                  >
                    {isCompleted ? <Check className="h-3.5 w-3.5" /> : idx + 1}
                  </span>
                  <span
                    className={`whitespace-nowrap text-xs font-medium ${
                      isCurrent ? 'text-[#101828]' : 'text-[#475467]'
                    }`}
                  >
                    {stage.label}
                  </span>
                </div>
                {idx < STAGES.length - 1 ? (
                  <div
                    className={`h-px flex-1 ${
                      idx < activeIdx ? 'bg-[#047857]' : 'bg-[#E4E7EC]'
                    }`}
                  />
                ) : null}
              </li>
            );
          })}
        </ol>
      </div>
    </div>
  );
}
