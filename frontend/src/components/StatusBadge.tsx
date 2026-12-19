const STATUS_STYLES: Record<string, string> = {
  queued: 'bg-[#F2F4F7] text-[#475467] border-[#E4E7EC]',
  uploaded: 'bg-[#F2F4F7] text-[#475467] border-[#E4E7EC]',
  planning: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  processing: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  researching: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  analyzing: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  synthesizing: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  evaluating: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  finalizing: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  running: 'bg-[#EFF6FF] text-[#1D4ED8] border-[#BFDBFE]',
  self_correcting: 'bg-[#F5F3FF] text-[#7C3AED] border-[#DDD6FE]',
  awaiting_approval: 'bg-[#FEF3C7] text-[#B45309] border-[#FDE68A]',
  pending_approval: 'bg-[#FEF3C7] text-[#B45309] border-[#FDE68A]',
  draft: 'bg-[#F2F4F7] text-[#475467] border-[#E4E7EC]',
  completed: 'bg-[#ECFDF5] text-[#047857] border-[#A7F3D0]',
  approved: 'bg-[#ECFDF5] text-[#047857] border-[#A7F3D0]',
  indexed: 'bg-[#ECFDF5] text-[#047857] border-[#A7F3D0]',
  active: 'bg-[#ECFDF5] text-[#047857] border-[#A7F3D0]',
  rejected: 'bg-[#FEF2F2] text-[#B91C1C] border-[#FECACA]',
  failed: 'bg-[#FEF2F2] text-[#B91C1C] border-[#FECACA]',
  cancelled: 'bg-[#FEF2F2] text-[#B91C1C] border-[#FECACA]',
  superseded: 'bg-[#F2F4F7] text-[#475467] border-[#E4E7EC]',
  archived: 'bg-[#F2F4F7] text-[#475467] border-[#E4E7EC]',
};

const LABELS: Record<string, string> = {
  awaiting_approval: 'Awaiting approval',
  pending_approval: 'Pending approval',
  self_correcting: 'Self-correcting',
};

export function StatusBadge({ status }: { status: string }) {
  const style = STATUS_STYLES[status] || 'bg-[#F2F4F7] text-[#475467] border-[#E4E7EC]';
  const label =
    LABELS[status] || status.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());

  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${style}`}
    >
      {label}
    </span>
  );
}
