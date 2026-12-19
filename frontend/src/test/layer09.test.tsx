import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../contexts/AuthContext';
import { ToastProvider } from '../contexts/ToastContext';
import { AppRoutes } from '../App';
import { ApiProblemError } from '../api/client';
import * as endpoints from '../api/endpoints';
import type {
  DocumentResponse,
  ResearchReportResponse,
  ResearchSessionDetail,
  ResearchSessionSummary,
  RuntimeConfigSummary,
  UserProfileResponse,
  UserRole,
} from '../types/api';

vi.mock('@microsoft/fetch-event-source', () => ({
  fetchEventSource: vi.fn().mockResolvedValue(undefined),
}));

function makeProfile(role: UserRole = 'admin'): UserProfileResponse {
  return {
    id: 'user-1',
    email: 'ada@lab.org',
    full_name: 'Ada Lovelace',
    role,
    is_active: true,
    created_at: '2026-01-01T00:00:00Z',
    workspaces: [
      {
        id: 'ws-1',
        name: 'Primary Lab',
        slug: 'primary-lab',
        workspace_role: role,
      },
    ],
  };
}

function makeDoc(overrides: Partial<DocumentResponse> = {}): DocumentResponse {
  return {
    id: 'doc-1',
    workspace_id: 'ws-1',
    uploaded_by: 'user-1',
    document_family_id: 'fam-1',
    version_number: 1,
    is_latest: true,
    visibility: 'workspace',
    filename: 'architecture-brief.pdf',
    mime_type: 'application/pdf',
    sha256_hash: 'abc123',
    file_size_bytes: 2048,
    status: 'indexed',
    chunk_count: 14,
    deduplicated: false,
    created_at: '2026-01-02T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    ...overrides,
  };
}

function makeSummary(overrides: Partial<ResearchSessionSummary> = {}): ResearchSessionSummary {
  return {
    session_id: 'sess-1',
    request_id: 'req-1',
    workspace_id: 'ws-1',
    title: 'Qdrant Hybrid Grounding Study',
    execution_mode: 'supervised',
    research_depth: 'deep',
    status: 'waiting_report_approval',
    current_stage: 'hitl_report_approval',
    attempt_number: 1,
    self_correction_count: 1,
    human_revision_count: 0,
    version: 3,
    created_at: '2026-01-03T00:00:00Z',
    ...overrides,
  };
}

function makeDetail(overrides: Partial<ResearchSessionDetail> = {}): ResearchSessionDetail {
  return {
    ...makeSummary(),
    prompt: 'Analyze hybrid RAG grounding accuracy under enterprise constraints.',
    hitl_gate: 'report_approval',
    research_plan_json: {
      objective: 'Evaluate dense vs sparse hybrid retrieval precision.',
      sub_questions: [
        {
          question_id: 'SQ-1',
          question: 'How does Qdrant RRF perform on multi-hop technical briefs?',
          target_tracks: ['document_rag'],
        },
      ],
    },
    evaluations: [
      {
        id: 'eval-1',
        iteration_number: 1,
        grounding_score: 0.91,
        completeness_score: 0.88,
        consistency_score: 0.9,
        overall_score: 0.9,
        passed: true,
        fact_check_summary: { supported: 8, partial: 1, contradicted: 0, unverified: 0 },
        evaluated_at: '2026-01-03T01:00:00Z',
      },
    ],
    latest_report: {
      id: 'rep-1',
      report_version: 2,
      title: 'Hybrid Grounding Findings',
      executive_summary: 'Hybrid retrieval improves citation recall by 24% across workspace PDFs.',
      approval_status: 'pending_review',
      version: 2,
      created_at: '2026-01-03T01:05:00Z',
    },
    citations: [],
    approvals: [],
    latest_events: [
      {
        seq: 5,
        event_type: 'qa.evaluated',
        payload_json: { passed: true },
        created_at: '2026-01-03T01:00:00Z',
      },
    ],
    ...overrides,
  };
}

function makeReport(): ResearchReportResponse {
  return {
    id: 'rep-1',
    session_id: 'sess-1',
    workspace_id: 'ws-1',
    report_version: 2,
    title: 'Hybrid Grounding Findings',
    executive_summary: 'Hybrid retrieval improves recall across internal PDFs.',
    structured_payload: {
      limitations: ['Single benchmark corpus tested.'],
    },
    markdown_content:
      '# Key Findings\n\nDense plus lexical search reduces hallucinations significantly [C-001].',
    citations: [
      {
        id: 'cit-1',
        citation_code: 'C-001',
        source_type: 'document',
        document_id: 'doc-1',
        title: 'Enterprise RAG Benchmark 2026',
        excerpt: 'Combining dense embeddings with BM25 reduced unsupported claims by 31%.',
        location_meta: { page_number: 4, section_heading: 'Results' },
        retrieved_at: '2026-01-03T00:45:00Z',
      },
    ],
    approval_status: 'pending_review',
    version: 2,
    created_at: '2026-01-03T01:05:00Z',
    updated_at: '2026-01-03T01:05:00Z',
  };
}

function renderAt(initialPath: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <AuthProvider>
          <MemoryRouter initialEntries={[initialPath]}>
            <AppRoutes />
          </MemoryRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

describe('Layer 09 Frontend Studio', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
  });

  it('redirects unauthenticated visitors to /login and authenticates cleanly', async () => {
    const user = userEvent.setup();
    vi.spyOn(endpoints.authApi, 'getMe')
      .mockRejectedValueOnce(new Error('No session'))
      .mockResolvedValue(makeProfile('researcher'));
    vi.spyOn(endpoints.authApi, 'login').mockResolvedValue({
      access_token: 'tok-access',
      refresh_token: 'tok-refresh',
      token_type: 'bearer',
      expires_in: 900,
      user: makeProfile('researcher'),
    });
    vi.spyOn(endpoints.runsApi, 'list').mockResolvedValue({
      items: [makeSummary()],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    vi.spyOn(endpoints.documentsApi, 'list').mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 1,
      has_next: false,
    });
    vi.spyOn(endpoints.knowledgeApi, 'list').mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 1,
      has_next: false,
    });

    renderAt('/dashboard');

    expect(await screen.findByText(/sign in to studio/i)).toBeInTheDocument();

    await user.type(screen.getByLabelText(/email address/i), 'ada@lab.org');
    await user.type(screen.getByLabelText(/password/i), 'supersecret');
    await user.click(screen.getByRole('button', { name: /sign in to studio/i }));

    expect(await screen.findByText(/workspace overview/i)).toBeInTheDocument();
    expect(screen.getByText('Qdrant Hybrid Grounding Study')).toBeInTheDocument();
  });

  it('validates NewResearchPage form and creates a run with attached documents', async () => {
    const user = userEvent.setup();
    sessionStorage.setItem('air_refresh_token', 'tok-refresh');
    vi.spyOn(endpoints.authApi, 'getMe').mockResolvedValue(makeProfile('researcher'));
    vi.spyOn(endpoints.documentsApi, 'list').mockResolvedValue({
      items: [makeDoc()],
      total: 1,
      page: 1,
      page_size: 50,
      has_next: false,
    });
    const createSpy = vi.spyOn(endpoints.runsApi, 'create').mockResolvedValue({
      ...makeSummary({ session_id: 'sess-new', title: 'New Valid Investigation' }),
    });
    vi.spyOn(endpoints.runsApi, 'getDetail').mockResolvedValue(
      makeDetail({ session_id: 'sess-new', title: 'New Valid Investigation', status: 'queued' }),
    );

    renderAt('/runs/new');

    expect(await screen.findByText(/launch research investigation/i)).toBeInTheDocument();

    // Trigger validation errors
    await user.click(screen.getByRole('button', { name: /start research run/i }));
    expect(await screen.findByText(/title must be at least 3 characters/i)).toBeInTheDocument();

    await user.type(screen.getByLabelText(/investigation title/i), 'New Valid Investigation');
    await user.type(
      screen.getByLabelText(/research prompt/i),
      'Evaluate Qdrant retrieval latency under multi-tenant filters.',
    );
    await user.click(screen.getByLabelText(/architecture-brief\.pdf/i));
    await user.click(screen.getByRole('button', { name: /start research run/i }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'New Valid Investigation',
          attached_document_ids: ['doc-1'],
        }),
      );
    });
    expect(await screen.findByText(/qa evaluation scorecard/i)).toBeInTheDocument();
  });

  it('opens CitationDrawer when clicking [C-001] and shows export restriction banner on 403', async () => {
    const user = userEvent.setup();
    sessionStorage.setItem('air_refresh_token', 'tok-refresh');
    vi.spyOn(endpoints.authApi, 'getMe').mockResolvedValue(makeProfile('researcher'));
    vi.spyOn(endpoints.reportsApi, 'get').mockResolvedValue(makeReport());
    vi.spyOn(endpoints.reportsApi, 'download').mockRejectedValue(
      new ApiProblemError({
        type: 'about:blank',
        title: 'Approval Required',
        status: 403,
        detail: 'Approved report status is required before export.',
        error_code: 'APPROVAL_REQUIRED_FOR_EXPORT',
      }),
    );

    renderAt('/reports/rep-1');

    expect(await screen.findByText('Hybrid Grounding Findings')).toBeInTheDocument();
    const pills = await screen.findAllByRole('button', { name: /\[C-001\]/i });
    await user.click(pills[0]);

    const drawer = await screen.findByLabelText('Citation Inspector');
    expect(drawer).toBeInTheDocument();
    expect(within(drawer).getByText('Enterprise RAG Benchmark 2026')).toBeInTheDocument();
    expect(
      within(drawer).getByText(
        /combining dense embeddings with bm25 reduced unsupported claims/i,
      ),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'PDF' }));
    expect(
      await screen.findByText(/approved report status is required before export/i),
    ).toBeInTheDocument();
  });

  it('enforces feedback on ApprovalDashboard rejection and recovers from 409 conflict', async () => {
    const user = userEvent.setup();
    sessionStorage.setItem('air_refresh_token', 'tok-refresh');
    vi.spyOn(endpoints.authApi, 'getMe').mockResolvedValue(makeProfile('reviewer'));
    vi.spyOn(endpoints.runsApi, 'list').mockImplementation(async (params) => {
      if (params?.status === 'waiting_report_approval') {
        return {
          items: [makeSummary()],
          total: 1,
          page: 1,
          page_size: 25,
          has_next: false,
        };
      }
      return { items: [], total: 0, page: 1, page_size: 25, has_next: false };
    });
    vi.spyOn(endpoints.runsApi, 'getDetail').mockResolvedValue(makeDetail());
    const decisionSpy = vi
      .spyOn(endpoints.runsApi, 'submitDecision')
      .mockRejectedValueOnce(
        new ApiProblemError({
          type: 'about:blank',
          title: 'Conflict',
          status: 409,
          detail: 'Session version mismatch.',
          error_code: 'VERSION_CONFLICT',
        }),
      );

    renderAt('/approvals');

    expect(await screen.findByText(/human decision \(report approval\)/i)).toBeInTheDocument();

    // Missing feedback error
    await user.click(screen.getByRole('button', { name: /request revision/i }));
    expect(
      await screen.findByText(/feedback is required when rejecting or requesting revision/i),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText(/reviewer feedback/i), 'Add page 4 benchmark table.');
    await user.click(screen.getByRole('button', { name: /request revision/i }));

    await waitFor(() => {
      expect(decisionSpy).toHaveBeenCalledWith(
        'sess-1',
        expect.objectContaining({
          decision: 'rejected',
          rejection_mode: 'request_revision',
          expected_version: 3,
        }),
      );
    });
    expect(await screen.findByText(/version conflict detected/i)).toBeInTheDocument();
  });

  it('gates admin thresholds cleanly by role and submits updates for admins', async () => {
    const user = userEvent.setup();
    sessionStorage.setItem('air_refresh_token', 'tok-refresh');
    vi.spyOn(endpoints.authApi, 'getMe').mockResolvedValue(makeProfile('admin'));
    const runtimeConfig: RuntimeConfigSummary = {
      env: 'test',
      llm_provider: 'hybrid',
      ollama_default_model: 'qwen3:8b',
      ollama_fast_model: 'qwen3:4b',
      ollama_embedding_model: 'bge-m3',
      ollama_embedding_dim: 1024,
      groq_default_model: 'llama-3.3-70b-versatile',
      groq_fast_model: 'llama-3.1-8b-instant',
      allow_cloud_llm_with_private_docs: false,
      allow_self_approval: false,
      require_approval_for_export: true,
      max_self_correction_iterations: 2,
      max_hitl_revisions: 3,
      eval_min_grounding_score: 0.75,
      eval_min_completeness_score: 0.75,
      eval_min_consistency_score: 0.75,
      eval_min_overall_score: 0.75,
      eval_max_contradicted_claims: 0,
      eval_max_unverified_critical: 1,
    };
    vi.spyOn(endpoints.settingsApi, 'getRuntime').mockResolvedValue(runtimeConfig);
    const updateSpy = vi
      .spyOn(endpoints.settingsApi, 'updateThresholds')
      .mockResolvedValue(runtimeConfig);

    renderAt('/settings');

    expect(await screen.findByText(/settings & verified knowledge/i)).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: /runtime & thresholds/i }));

    expect(await screen.findByText('qwen3:8b')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /apply threshold overrides/i }));

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledTimes(1);
    });
  });

  it('lists and deletes documents on DocumentLibraryPage', async () => {
    const user = userEvent.setup();
    sessionStorage.setItem('air_refresh_token', 'tok-refresh');
    vi.spyOn(endpoints.authApi, 'getMe').mockResolvedValue(makeProfile('researcher'));
    vi.spyOn(endpoints.documentsApi, 'list').mockResolvedValue({
      items: [makeDoc()],
      total: 1,
      page: 1,
      page_size: 20,
      has_next: false,
    });
    const deleteSpy = vi.spyOn(endpoints.documentsApi, 'delete').mockResolvedValue(undefined);

    renderAt('/documents');

    expect(await screen.findByText('architecture-brief.pdf')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /delete architecture-brief\.pdf/i }));

    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith('doc-1');
    });
  });
});
