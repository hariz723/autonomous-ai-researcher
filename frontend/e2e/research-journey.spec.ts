import { test, expect } from '@playwright/test';

test.describe('Autonomous Research Platform E2E Journey', () => {
  test('full research lifecycle: login -> new run -> monitor -> approve -> report citation drawer', async ({
    page,
  }, testInfo) => {
    const isMocked = testInfo.project.name === 'mocked';

    if (isMocked) {
      let currentStatus = 'waiting_report_approval';
      let currentApprovalStatus = 'pending_review';
      let currentVersion = 2;

      await page.route('**/api/v1/**', async (route) => {
        const url = new URL(route.request().url());
        const path = url.pathname;
        const method = route.request().method();

        if (path === '/api/v1/auth/login' && method === 'POST') {
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              access_token: 'e2e-access-token',
              refresh_token: 'e2e-refresh-token',
              token_type: 'bearer',
              expires_in: 900,
              user: {
                id: 'user-e2e',
                email: 'ada@lab.org',
                full_name: 'Ada Lovelace',
                role: 'admin',
                is_active: true,
                created_at: '2026-01-01T00:00:00Z',
              },
            }),
          });
        }

        if (path === '/api/v1/users/me' && method === 'GET') {
          const authHeader = route.request().headers()['authorization'] || '';
          if (!authHeader.includes('e2e-access-token')) {
            return route.fulfill({ status: 401, contentType: 'application/json', body: '{}' });
          }
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              id: 'user-e2e',
              email: 'ada@lab.org',
              full_name: 'Ada Lovelace',
              role: 'admin',
              is_active: true,
              created_at: '2026-01-01T00:00:00Z',
              workspaces: [
                {
                  id: 'ws-e2e',
                  name: 'E2E Workspace',
                  slug: 'e2e-workspace',
                  workspace_role: 'admin',
                },
              ],
            }),
          });
        }

        if (path === '/api/v1/documents' && method === 'GET') {
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              items: [
                {
                  id: 'doc-e2e-1',
                  workspace_id: 'ws-e2e',
                  uploaded_by: 'user-e2e',
                  document_family_id: 'fam-1',
                  version_number: 1,
                  is_latest: true,
                  visibility: 'workspace',
                  filename: 'qdrant-whitepaper.pdf',
                  mime_type: 'application/pdf',
                  sha256_hash: 'deadbeef',
                  file_size_bytes: 4096,
                  status: 'indexed',
                  chunk_count: 18,
                  deduplicated: false,
                  created_at: '2026-01-01T00:00:00Z',
                  updated_at: '2026-01-01T00:00:00Z',
                },
              ],
              total: 1,
              page: 1,
              page_size: 50,
              has_next: false,
            }),
          });
        }

        if (path === '/api/v1/knowledge' && method === 'GET') {
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              items: [],
              total: 0,
              page: 1,
              page_size: 20,
              has_next: false,
            }),
          });
        }

        if (path === '/api/v1/runs' && method === 'GET') {
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              items: [
                {
                  session_id: 'sess-e2e-1',
                  request_id: 'req-e2e-1',
                  workspace_id: 'ws-e2e',
                  title: 'E2E Enterprise RAG Audit',
                  execution_mode: 'supervised',
                  research_depth: 'deep',
                  status: currentStatus,
                  current_stage:
                    currentStatus === 'completed' ? 'completed' : 'hitl_report_approval',
                  attempt_number: 1,
                  self_correction_count: 1,
                  human_revision_count: 0,
                  version: currentVersion,
                  created_at: '2026-01-03T00:00:00Z',
                },
              ],
              total: 1,
              page: 1,
              page_size: 25,
              has_next: false,
            }),
          });
        }

        if (path === '/api/v1/runs' && method === 'POST') {
          return route.fulfill({
            status: 202,
            contentType: 'application/json',
            body: JSON.stringify({
              session_id: 'sess-e2e-1',
              request_id: 'req-e2e-1',
              workspace_id: 'ws-e2e',
              title: 'E2E Enterprise RAG Audit',
              execution_mode: 'supervised',
              research_depth: 'deep',
              status: currentStatus,
              current_stage: 'hitl_report_approval',
              attempt_number: 1,
              self_correction_count: 1,
              human_revision_count: 0,
              version: currentVersion,
              created_at: '2026-01-03T00:00:00Z',
            }),
          });
        }

        if (path === '/api/v1/runs/sess-e2e-1' && method === 'GET') {
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              session_id: 'sess-e2e-1',
              request_id: 'req-e2e-1',
              workspace_id: 'ws-e2e',
              title: 'E2E Enterprise RAG Audit',
              prompt: 'Analyze hybrid RAG grounding accuracy under enterprise constraints.',
              execution_mode: 'supervised',
              research_depth: 'deep',
              status: currentStatus,
              current_stage:
                currentStatus === 'completed' ? 'completed' : 'hitl_report_approval',
              attempt_number: 1,
              self_correction_count: 1,
              human_revision_count: 0,
              version: currentVersion,
              hitl_gate: currentStatus === 'completed' ? 'none' : 'report_approval',
              research_plan_json: {
                objective: 'Measure grounding accuracy across attached PDFs.',
                sub_questions: [
                  {
                    question_id: 'SQ-1',
                    question: 'How does hybrid search improve recall?',
                    target_tracks: ['document_rag'],
                  },
                ],
              },
              evaluations: [
                {
                  id: 'eval-e2e-1',
                  iteration_number: 1,
                  grounding_score: 0.94,
                  completeness_score: 0.9,
                  consistency_score: 0.95,
                  overall_score: 0.93,
                  passed: true,
                  fact_check_summary: { supported: 9, partial: 0, contradicted: 0, unverified: 0 },
                  evaluated_at: '2026-01-03T00:10:00Z',
                },
              ],
              latest_report: {
                id: 'rep-e2e-1',
                report_version: 1,
                title: 'E2E Hybrid Grounding Report',
                executive_summary: 'Verified hybrid retrieval boosts precision by 28%.',
                approval_status: currentApprovalStatus,
                version: 1,
                created_at: '2026-01-03T00:12:00Z',
              },
              citations: [],
              approvals: [],
              latest_events: [
                {
                  seq: 1,
                  event_type: 'qa.evaluated',
                  payload_json: { passed: true },
                  created_at: '2026-01-03T00:10:00Z',
                },
              ],
              created_at: '2026-01-03T00:00:00Z',
            }),
          });
        }

        if (path === '/api/v1/runs/sess-e2e-1/events') {
          return route.fulfill({
            status: 200,
            contentType: 'text/event-stream',
            body: 'id: 1\nevent: qa.evaluated\ndata: {"seq":1,"session_id":"sess-e2e-1","event_type":"qa.evaluated","payload":{"passed":true}}\n\n',
          });
        }

        if (path === '/api/v1/runs/sess-e2e-1/decision' && method === 'POST') {
          currentStatus = 'completed';
          currentApprovalStatus = 'approved';
          currentVersion += 1;
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({ status: 'completed', version: currentVersion }),
          });
        }

        if (path === '/api/v1/reports/rep-e2e-1' && method === 'GET') {
          return route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              id: 'rep-e2e-1',
              session_id: 'sess-e2e-1',
              workspace_id: 'ws-e2e',
              report_version: 1,
              title: 'E2E Hybrid Grounding Report',
              executive_summary: 'Verified hybrid retrieval boosts precision by 28%.',
              structured_payload: { limitations: ['Controlled single-tenant dataset.'] },
              markdown_content: '# Summary\n\nHybrid search reduces ungrounded claims [C-001].',
              citations: [
                {
                  id: 'cit-e2e-1',
                  citation_code: 'C-001',
                  source_type: 'document',
                  document_id: 'doc-e2e-1',
                  title: 'Qdrant Hybrid Benchmark Whitepaper',
                  excerpt: 'Hybrid RRF outperformed dense-only baselines by 28% recall.',
                  location_meta: { page_number: 2, section_heading: 'Benchmarks' },
                  retrieved_at: '2026-01-03T00:05:00Z',
                },
              ],
              approval_status: currentApprovalStatus,
              version: 1,
              created_at: '2026-01-03T00:12:00Z',
              updated_at: '2026-01-03T00:15:00Z',
            }),
          });
        }

        return route.fulfill({ status: 404, contentType: 'application/json', body: '{}' });
      });
    }

    await page.goto('/login');
    await expect(page.getByRole('button', { name: /sign in to studio/i })).toBeVisible();

    await page.getByLabel(/email address/i).fill('ada@lab.org');
    await page.getByLabel(/password/i).fill('supersecret');
    await page.getByRole('button', { name: /sign in to studio/i }).click();

    await expect(page.getByText(/workspace overview/i)).toBeVisible();

    // Launch new research session
    await page.getByRole('link', { name: /new research/i }).first().click();
    await page.getByLabel(/investigation title/i).fill('E2E Enterprise RAG Audit');
    await page
      .getByLabel(/research prompt/i)
      .fill('Analyze hybrid RAG grounding accuracy under enterprise constraints.');
    await page.getByLabel(/qdrant-whitepaper\.pdf/i).check();
    await page.getByRole('button', { name: /start research run/i }).click();

    await expect(page.getByText(/qa evaluation scorecard/i)).toBeVisible();
    await expect(page.getByText(/review & decide/i)).toBeVisible();

    // Approve in HITL queue
    await page.getByRole('link', { name: /review & decide/i }).click();
    await expect(page.getByText(/human decision \(report approval\)/i)).toBeVisible();
    await page.getByRole('button', { name: /^approve$/i }).click();

    // Open final report & inspect clickable citation
    await page.getByRole('link', { name: /open full report & citations/i }).click();
    await expect(page.getByText('E2E Hybrid Grounding Report')).toBeVisible();
    await page.getByRole('button', { name: /\[C-001\]/i }).first().click();

    const drawer = page.getByLabel('Citation Inspector');
    await expect(drawer).toBeVisible();
    await expect(drawer.getByText('Qdrant Hybrid Benchmark Whitepaper')).toBeVisible();
  });
});
