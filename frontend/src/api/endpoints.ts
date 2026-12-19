import { apiDownloadBlob, apiFetch } from './client';
import type {
  CreateResearchRunRequest,
  DocumentResponse,
  DocumentVisibility,
  ExecutionTimelineResponse,
  HITLDecisionRequest,
  KnowledgeEntryResponse,
  KnowledgeStatus,
  PaginatedResponse,
  ReportExportFormat,
  ResearchReportResponse,
  ResearchSessionDetail,
  ResearchSessionSummary,
  RuntimeConfigSummary,
  ThresholdOverrideRequest,
  TokenPairResponse,
  UpdateKnowledgeRequest,
  UserProfileResponse,
  UserResponse,
} from '../types/api';

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && String(v).trim() !== '') {
      sp.set(k, String(v));
    }
  }
  const str = sp.toString();
  return str ? `?${str}` : '';
}

export const authApi = {
  login: (payload: { email: string; password: string }) =>
    apiFetch<TokenPairResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
      skipAuthRefresh: true,
    }),

  register: (payload: { email: string; full_name: string; password: string }) =>
    apiFetch<UserResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
      skipAuthRefresh: true,
    }),

  logout: (refreshToken: string) =>
    apiFetch<void>('/auth/logout', {
      method: 'POST',
      body: JSON.stringify({ refresh_token: refreshToken }),
      skipAuthRefresh: true,
    }),

  getMe: () => apiFetch<UserProfileResponse>('/users/me'),

  updateMe: (fullName: string) =>
    apiFetch<UserResponse>('/users/me', {
      method: 'PATCH',
      body: JSON.stringify({ full_name: fullName }),
    }),
};

export const documentsApi = {
  list: (params?: {
    status?: string;
    search?: string;
    only_latest?: boolean;
    page?: number;
    page_size?: number;
  }) =>
    apiFetch<PaginatedResponse<DocumentResponse>>(
      `/documents${buildQuery(params || {})}`,
    ),

  upload: (params: {
    file: File;
    visibility: DocumentVisibility;
    documentFamilyId?: string;
  }) => {
    const fd = new FormData();
    fd.append('file', params.file);
    fd.append('visibility', params.visibility);
    if (params.documentFamilyId) {
      fd.append('document_family_id', params.documentFamilyId);
    }
    return apiFetch<DocumentResponse>('/documents', {
      method: 'POST',
      body: fd,
    });
  },

  delete: (documentId: string) =>
    apiFetch<void>(`/documents/${documentId}`, { method: 'DELETE' }),
};

export const runsApi = {
  create: (payload: CreateResearchRunRequest) =>
    apiFetch<ResearchSessionSummary>('/runs', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  list: (params?: {
    status?: string;
    search?: string;
    from_date?: string;
    to_date?: string;
    page?: number;
    page_size?: number;
  }) =>
    apiFetch<PaginatedResponse<ResearchSessionSummary>>(
      `/runs${buildQuery(params || {})}`,
    ),

  getDetail: (sessionId: string) =>
    apiFetch<ResearchSessionDetail>(`/runs/${sessionId}`),

  getTimeline: (sessionId: string) =>
    apiFetch<ExecutionTimelineResponse>(`/runs/${sessionId}/timeline`),

  submitDecision: (sessionId: string, payload: HITLDecisionRequest) =>
    apiFetch<ResearchSessionSummary>(`/runs/${sessionId}/decision`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  cancel: (sessionId: string) =>
    apiFetch<ResearchSessionSummary>(`/runs/${sessionId}/cancel`, { method: 'POST' }),

  retry: (sessionId: string) =>
    apiFetch<ResearchSessionSummary>(`/runs/${sessionId}/retry`, { method: 'POST' }),
};

export const reportsApi = {
  get: (reportId: string) => apiFetch<ResearchReportResponse>(`/reports/${reportId}`),

  download: (reportId: string, format: ReportExportFormat) =>
    apiDownloadBlob(`/reports/${reportId}/download?format=${format}`, `report.${format}`),
};

export const knowledgeApi = {
  list: (params?: {
    query?: string;
    topic?: string;
    status?: KnowledgeStatus;
    page?: number;
    page_size?: number;
  }) =>
    apiFetch<PaginatedResponse<KnowledgeEntryResponse>>(
      `/knowledge${buildQuery(params || {})}`,
    ),

  update: (knowledgeId: string, payload: UpdateKnowledgeRequest) =>
    apiFetch<KnowledgeEntryResponse>(`/knowledge/${knowledgeId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  delete: (knowledgeId: string) =>
    apiFetch<void>(`/knowledge/${knowledgeId}`, { method: 'DELETE' }),
};

export const settingsApi = {
  getRuntime: () => apiFetch<RuntimeConfigSummary>('/settings/runtime'),

  updateThresholds: (payload: ThresholdOverrideRequest) =>
    apiFetch<RuntimeConfigSummary>('/settings/thresholds', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
};
