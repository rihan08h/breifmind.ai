import axios from 'axios';

export const DEFAULT_BACKEND_URL = 'http://localhost:8000';

export function getBackendBaseUrl() {
  return (
    import.meta.env.VITE_API_BASE_URL ||
    localStorage.getItem('lumiq_api_base_url') ||
    DEFAULT_BACKEND_URL
  ).replace(/\/$/, '');
}

export const apiClient = axios.create({
  timeout: 15000,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.request.use((config) => {
  config.baseURL = getBackendBaseUrl();
  return config;
});

export async function checkBackendHealth() {
  const res = await apiClient.get('/api/health');
  return res.data;
}

export async function fetchProjects() {
  const res = await apiClient.get('/api/projects');
  return res.data;
}

export async function fetchProjectById(projectId) {
  const res = await apiClient.get(`/api/projects/${projectId}`);
  return res.data;
}

export async function analyzePromptRemote({
  prompt,
  title,
  domainHint,
  pmOwner = '@Paula',
  engLead = '@Edward',
}) {
  const res = await apiClient.post('/api/projects/analyze', {
    prompt,
    title: title || null,
    domain_hint: domainHint || null,
    pm_owner: pmOwner,
    eng_lead: engLead,
  });
  return res.data;
}

export async function deleteProjectRemote(projectId) {
  const res = await apiClient.delete(`/api/projects/${projectId}`);
  return res.data;
}

export async function answerQuestionRemote(projectId, questionId, answer) {
  const res = await apiClient.post(`/api/projects/${projectId}/answer`, {
    question_id: questionId,
    answer,
  });
  return res.data;
}

export async function createRequirementRemote(projectId, payload) {
  const res = await apiClient.post(
    `/api/projects/${projectId}/requirements`,
    payload
  );
  return res.data;
}

export async function updateRequirementRemote(projectId, reqId, patch) {
  const res = await apiClient.patch(
    `/api/projects/${projectId}/requirements/${reqId}`,
    patch
  );
  return res.data;
}

export async function resolveConflictRemote(
  projectId,
  conflictId,
  resolutionChoice,
  keepStatement = null
) {
  const res = await apiClient.post(
    `/api/projects/${projectId}/conflicts/${conflictId}/resolve`,
    {
      resolution_choice: resolutionChoice,
      keep_statement: keepStatement,
    }
  );
  return res.data;
}

export async function compileBriefRemote(projectId, allowOpenGaps = true) {
  const res = await apiClient.post(`/api/projects/${projectId}/compile`, {
    allow_open_gaps: allowOpenGaps,
  });
  return res.data;
}

export async function updateSectionRemote(projectId, sectionKey, content) {
  const res = await apiClient.put(
    `/api/projects/${projectId}/sections/${sectionKey}`,
    { content }
  );
  return res.data;
}

export function getPdfExportUrl(projectId) {
  return `${getBackendBaseUrl()}/api/projects/${projectId}/export/pdf`;
}

export function getMarkdownExportUrl(projectId) {
  return `${getBackendBaseUrl()}/api/projects/${projectId}/export/markdown`;
}
