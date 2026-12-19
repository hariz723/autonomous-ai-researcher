import type { ProblemDetail, TokenPairResponse } from '../types/api';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) || '/api/v1';
const REFRESH_STORAGE_KEY = 'researcher_refresh_token';
const WORKSPACE_STORAGE_KEY = 'researcher_workspace_id';

export class ApiProblemError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly title: string;
  readonly detail: string;
  readonly correlationId: string | null;
  readonly errors: ProblemDetail['errors'];

  constructor(problem: ProblemDetail) {
    super(problem.detail || problem.title);
    this.name = 'ApiProblemError';
    this.status = problem.status;
    this.errorCode = problem.error_code;
    this.title = problem.title;
    this.detail = problem.detail;
    this.correlationId = problem.correlation_id ?? null;
    this.errors = problem.errors ?? null;
  }
}

let inMemoryAccessToken: string | null = null;
let activeRefreshPromise: Promise<string | null> | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export function setAccessToken(token: string | null): void {
  inMemoryAccessToken = token;
}

export function getStoredRefreshToken(): string | null {
  try {
    return window.sessionStorage.getItem(REFRESH_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredRefreshToken(token: string | null): void {
  try {
    if (token) {
      window.sessionStorage.setItem(REFRESH_STORAGE_KEY, token);
    } else {
      window.sessionStorage.removeItem(REFRESH_STORAGE_KEY);
    }
  } catch {
    // Ignore storage unavailability
  }
}

export function getStoredWorkspaceId(): string | null {
  try {
    return window.sessionStorage.getItem(WORKSPACE_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredWorkspaceId(workspaceId: string | null): void {
  try {
    if (workspaceId) {
      window.sessionStorage.setItem(WORKSPACE_STORAGE_KEY, workspaceId);
    } else {
      window.sessionStorage.removeItem(WORKSPACE_STORAGE_KEY);
    }
  } catch {
    // Ignore storage unavailability
  }
}

export function registerUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function getApiBase(): string {
  return API_BASE;
}

async function parseProblemError(response: Response): Promise<ApiProblemError> {
  try {
    const body = (await response.json()) as Partial<ProblemDetail>;
    if (body && typeof body.detail === 'string' && typeof body.error_code === 'string') {
      return new ApiProblemError({
        type: body.type || 'about:blank',
        title: body.title || response.statusText || 'Request Error',
        status: body.status || response.status,
        detail: body.detail,
        error_code: body.error_code,
        correlation_id: body.correlation_id ?? null,
        errors: body.errors ?? null,
      });
    }
  } catch {
    // Non-JSON error response fallback
  }
  return new ApiProblemError({
    type: 'about:blank',
    title: response.statusText || 'HTTP Error',
    status: response.status,
    detail: `Request failed with status ${response.status}`,
    error_code: `HTTP_${response.status}`,
  });
}

export async function refreshAccessTokenSingleFlight(): Promise<string | null> {
  const refreshToken = getStoredRefreshToken();
  if (!refreshToken) {
    return null;
  }
  if (activeRefreshPromise) {
    return activeRefreshPromise;
  }

  activeRefreshPromise = (async () => {
    try {
      const resp = await fetch(`${API_BASE}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!resp.ok) {
        setAccessToken(null);
        setStoredRefreshToken(null);
        return null;
      }
      const data = (await resp.json()) as TokenPairResponse;
      setAccessToken(data.access_token);
      setStoredRefreshToken(data.refresh_token);
      return data.access_token;
    } catch {
      return null;
    } finally {
      activeRefreshPromise = null;
    }
  })();

  return activeRefreshPromise;
}

export interface ApiFetchOptions extends RequestInit {
  skipAuthRefresh?: boolean;
  workspaceId?: string | null;
}

export async function apiFetch<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const { skipAuthRefresh = false, workspaceId, headers: customHeaders, ...rest } = options;

  const buildHeaders = (tokenOverride?: string | null): Headers => {
    const h = new Headers(customHeaders);
    const activeToken = tokenOverride !== undefined ? tokenOverride : inMemoryAccessToken;
    if (activeToken && !h.has('Authorization')) {
      h.set('Authorization', `Bearer ${activeToken}`);
    }
    const wsId = workspaceId !== undefined ? workspaceId : getStoredWorkspaceId();
    if (wsId && !h.has('X-Workspace-Id')) {
      h.set('X-Workspace-Id', wsId);
    }
    if (!(rest.body instanceof FormData) && rest.body !== undefined && !h.has('Content-Type')) {
      h.set('Content-Type', 'application/json');
    }
    return h;
  };

  let response = await fetch(`${API_BASE}${path}`, {
    ...rest,
    headers: buildHeaders(),
  });

  if (response.status === 401 && !skipAuthRefresh) {
    const refreshed = await refreshAccessTokenSingleFlight();
    if (refreshed) {
      response = await fetch(`${API_BASE}${path}`, {
        ...rest,
        headers: buildHeaders(refreshed),
      });
    } else if (unauthorizedHandler) {
      unauthorizedHandler();
    }
  }

  if (!response.ok) {
    throw await parseProblemError(response);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export async function apiDownloadBlob(
  path: string,
  fallbackFilename: string,
): Promise<{ blob: Blob; filename: string }> {
  const makeRequest = async (tokenOverride?: string | null): Promise<Response> => {
    const headers = new Headers();
    const token = tokenOverride !== undefined ? tokenOverride : inMemoryAccessToken;
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    const wsId = getStoredWorkspaceId();
    if (wsId) {
      headers.set('X-Workspace-Id', wsId);
    }
    return fetch(`${API_BASE}${path}`, { headers });
  };

  let response = await makeRequest();
  if (response.status === 401) {
    const refreshed = await refreshAccessTokenSingleFlight();
    if (refreshed) {
      response = await makeRequest(refreshed);
    }
  }
  if (!response.ok) {
    throw await parseProblemError(response);
  }

  const disposition = response.headers.get('Content-Disposition') || '';
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const filename = match?.[1] || fallbackFilename;
  const blob = await response.blob();
  return { blob, filename };
}
