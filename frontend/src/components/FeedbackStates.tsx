import React, { useState } from 'react';
import { AlertCircle, Check, Copy } from 'lucide-react';
import { ApiProblemError } from '../api/client';

export function Skeleton({ className = 'h-5 w-full' }: { className?: string }) {
  return <div className={`animate-pulse rounded bg-[#E4E7EC] ${className}`} />;
}

export function PageSkeleton() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-8 w-64" />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
        <Skeleton className="h-24" />
      </div>
      <Skeleton className="h-64" />
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-[#E4E7EC] bg-white px-6 py-12 text-center">
      {icon ? <div className="mb-3 text-[#475467]">{icon}</div> : null}
      <h3 className="text-sm font-semibold text-[#101828]">{title}</h3>
      <p className="mt-1 max-w-md text-sm text-[#475467]">{description}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

export function ErrorBanner({
  error,
  fallbackMessage = 'Unable to load requested data.',
}: {
  error: unknown;
  fallbackMessage?: string;
}) {
  const [copied, setCopied] = useState(false);

  if (!error) return null;

  const isProblem = error instanceof ApiProblemError;
  const title = isProblem ? error.title : 'Request Failed';
  const detail = isProblem
    ? error.detail
    : error instanceof Error
      ? error.message
      : fallbackMessage;
  const correlationId = isProblem ? error.correlationId : null;

  const handleCopy = async () => {
    if (!correlationId) return;
    try {
      await navigator.clipboard.writeText(correlationId);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard unavailable
    }
  };

  return (
    <div
      role="alert"
      className="flex flex-col gap-2 rounded-lg border border-[#FECACA] bg-[#FEF2F2] p-4 text-sm text-[#B91C1C]"
    >
      <div className="flex items-start gap-2.5">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold">{title}</p>
          <p className="mt-0.5 text-[#991B1B]">{detail}</p>
        </div>
        {correlationId ? (
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1 rounded border border-[#FECACA] bg-white px-2 py-1 font-mono text-xs text-[#991B1B] hover:bg-[#FEF2F2]"
          >
            {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
            {correlationId}
          </button>
        ) : null}
      </div>
    </div>
  );
}
