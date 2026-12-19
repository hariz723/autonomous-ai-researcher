import { useEffect, useRef, useState } from 'react';
import { fetchEventSource } from '@microsoft/fetch-event-source';
import { useQueryClient } from '@tanstack/react-query';
import {
  getAccessToken,
  getApiBase,
  getStoredWorkspaceId,
  refreshAccessTokenSingleFlight,
} from '../api/client';

export type SSEConnectionState = 'idle' | 'connecting' | 'connected' | 'reconnecting' | 'closed';

export interface StreamRunEvent {
  seq: number;
  session_id: string;
  event_type: string;
  payload: Record<string, unknown>;
  timestamp?: string;
}

const TERMINAL_EVENTS = new Set([
  'run_completed',
  'run_rejected',
  'run_failed',
  'run_cancelled',
  'hitl_expired',
]);

const TERMINAL_STATUSES = new Set(['completed', 'rejected', 'failed', 'cancelled']);

export function useRunEventStream(
  sessionId: string | undefined,
  currentStatus?: string,
  initialAfterSeq = 0,
) {
  const queryClient = useQueryClient();
  const [events, setEvents] = useState<StreamRunEvent[]>([]);
  const [connectionState, setConnectionState] = useState<SSEConnectionState>('idle');
  const lastSeqRef = useRef<number>(initialAfterSeq);

  const isTerminal = Boolean(currentStatus && TERMINAL_STATUSES.has(currentStatus));

  useEffect(() => {
    if (!sessionId || isTerminal) {
      setConnectionState(isTerminal ? 'closed' : 'idle');
      return;
    }

    const controller = new AbortController();
    let active = true;

    const connect = async () => {
      setConnectionState('connecting');
      const headers: Record<string, string> = {};
      const token = getAccessToken();
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }
      const wsId = getStoredWorkspaceId();
      if (wsId) {
        headers['X-Workspace-Id'] = wsId;
      }
      if (lastSeqRef.current > 0) {
        headers['Last-Event-ID'] = String(lastSeqRef.current);
      }

      try {
        await fetchEventSource(
          `${getApiBase()}/runs/${sessionId}/events?after_seq=${lastSeqRef.current}`,
          {
            method: 'GET',
            headers,
            signal: controller.signal,
            openWhenHidden: true,
            async onopen(response) {
              if (response.ok) {
                if (active) setConnectionState('connected');
                return;
              }
              if (response.status === 401) {
                const refreshed = await refreshAccessTokenSingleFlight();
                if (refreshed) {
                  throw new Error('RETRY_AFTER_REFRESH');
                }
              }
              throw new Error(`SSE HTTP ${response.status}`);
            },
            onmessage(msg) {
              if (!msg.data) return;
              try {
                const parsed = JSON.parse(msg.data) as StreamRunEvent;
                const seqNum = typeof parsed.seq === 'number' ? parsed.seq : lastSeqRef.current + 1;
                if (seqNum <= lastSeqRef.current) return;
                lastSeqRef.current = seqNum;
                const normalized: StreamRunEvent = {
                  ...parsed,
                  seq: seqNum,
                  event_type: msg.event || parsed.event_type || 'agent_progress',
                };
                if (active) {
                  setEvents((prev) => [...prev, normalized]);
                }
                queryClient.invalidateQueries({ queryKey: ['run-detail', sessionId] });
                queryClient.invalidateQueries({ queryKey: ['run-timeline', sessionId] });
                if (TERMINAL_EVENTS.has(normalized.event_type)) {
                  if (active) setConnectionState('closed');
                  controller.abort();
                }
              } catch {
                // Ignore non-JSON keepalive frames
              }
            },
            onclose() {
              if (active) setConnectionState('closed');
            },
            onerror() {
              if (active && !controller.signal.aborted) {
                setConnectionState('reconnecting');
              }
            },
          },
        );
      } catch {
        if (active && !controller.signal.aborted) {
          setConnectionState('reconnecting');
        }
      }
    };

    void connect();

    return () => {
      active = false;
      controller.abort();
    };
  }, [sessionId, isTerminal, queryClient]);

  return {
    events,
    connectionState,
    isFallbackPolling: connectionState === 'reconnecting',
  };
}
