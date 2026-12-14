import axios from 'axios';

export const DEFAULT_BACKEND_URL = 'http://localhost:8000';
export const TIMEOUT_DEFAULT_MS = 30000;
export const TIMEOUT_AUTH_MS = 45000;
export const TIMEOUT_BUILD_SUBMIT_MS = 30000;
export const TIMEOUT_TASK_POLL_MS = 15000;
export const TIMEOUT_AI_DISCOVERY_MS = 120000;
export const TIMEOUT_CODE_CHAT_MS = 300000;
let accessToken = null;
let refreshRequest = null;

const LOCAL_CLIENT_STORAGE_KEY = 'briefmind_local_client_id';

export function getLocalClientId() {
  if (typeof window === 'undefined') return '';
  try {
    let existing = sessionStorage.getItem(LOCAL_CLIENT_STORAGE_KEY);
    if (!existing || !/^[a-zA-Z0-9_-]{8,64}$/.test(existing)) {
      const rand =
        typeof crypto !== 'undefined' && crypto.randomUUID
          ? crypto.randomUUID().replace(/-/g, '').slice(0, 16)
          : `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
      existing = `cli_${rand}`;
      sessionStorage.setItem(LOCAL_CLIENT_STORAGE_KEY, existing);
    }
    return existing;
  } catch {
    return '';
  }
}

export function getBackendBaseUrl() {
  const configured = (
    import.meta.env.VITE_API_BASE_URL ||
    localStorage.getItem('lumiq_api_base_url') ||
    ''
  ).trim();
  if (configured) {
    return configured.replace(/\/$/, '');
  }
  // A browser without a separate API origin must use its own HTTP and WS origin.
  return typeof window !== 'undefined' ? '' : DEFAULT_BACKEND_URL;
}

export function buildWebSocketUrl(pathWithQuery) {
  const base = getBackendBaseUrl();
  const origin =
    base ||
    (typeof window !== 'undefined' ? window.location.origin : DEFAULT_BACKEND_URL);
  const url = new URL(pathWithQuery, origin.endsWith('/') ? origin : `${origin}/`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
}

export const apiClient = axios.create({
  timeout: TIMEOUT_DEFAULT_MS,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.request.use((config) => {
  config.baseURL = getBackendBaseUrl();
  config.headers = config.headers || {};
  if (accessToken) {
    config.headers.Authorization = `Bearer ${accessToken}`;
  } else {
    const clientId = getLocalClientId();
    if (clientId) {
      config.headers['X-BriefMind-Client-Id'] = clientId;
    }
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error.config;
    const endpoint = original?.url || '';
    if (
      error.response?.status !== 401 ||
      !original ||
      original._authRetry ||
      endpoint.includes('/api/auth/login') ||
      endpoint.includes('/api/auth/register') ||
      endpoint.includes('/api/auth/refresh') ||
      endpoint.includes('/api/auth/logout')
    ) {
      throw error;
    }

    original._authRetry = true;
    try {
      if (!refreshRequest) {
        refreshRequest = apiClient
          .post('/api/auth/refresh', null, { _skipAuthRefresh: true })
          .then((response) => {
            setAuthTokens(response.data.access_token);
            return response.data.access_token;
          })
          .finally(() => {
            refreshRequest = null;
          });
      }
      const refreshedAccessToken = await refreshRequest;
      original.headers = original.headers || {};
      original.headers.Authorization = `Bearer ${refreshedAccessToken}`;
      return apiClient(original);
    } catch (refreshError) {
      setAuthTokens(null);
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new Event('briefmind-session-expired'));
      }
      throw refreshError;
    }
  }
);

export function setAuthTokens(nextAccessToken) {
  accessToken = nextAccessToken || null;
}

export function getAccessToken() {
  return accessToken;
}

export function isTransientNetworkError(error) {
  if (!error) return false;
  if (error.name === 'CanceledError' || error.code === 'ERR_CANCELED') return false;
  const status = error.response?.status;
  if (status === 502 || status === 503 || status === 504) return true;
  if (!error.response) {
    return (
      error.code === 'ERR_NETWORK' ||
      error.code === 'ECONNABORTED' ||
      error.code === 'ETIMEDOUT' ||
      /network error|timeout/i.test(String(error.message || ''))
    );
  }
  return false;
}

export async function withColdStartRetry(
  requestFn,
  { delaysMs = [2500, 4500, 7000, 10000], onRetry = null } = {}
) {
  let attempt = 0;
  while (true) {
    try {
      return await requestFn();
    } catch (error) {
      if (!isTransientNetworkError(error) || attempt >= delaysMs.length) {
        throw error;
      }
      const delay = delaysMs[attempt];
      attempt += 1;
      try {
        onRetry?.(attempt, delaysMs.length, delay);
      } catch {
        // Ignore UI callback errors
      }
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  }
}

export async function registerUserRemote({ email, name, password }, options = {}) {
  return withColdStartRetry(
    async () => {
      const res = await apiClient.post(
        '/api/auth/register',
        { email, name, password },
        { timeout: TIMEOUT_AUTH_MS }
      );
      return res.data;
    },
    { onRetry: options?.onRetry }
  );
}

export async function loginUserRemote({ email, password }, options = {}) {
  return withColdStartRetry(
    async () => {
      const res = await apiClient.post(
        '/api/auth/login',
        { email, password },
        { timeout: TIMEOUT_AUTH_MS }
      );
      return res.data;
    },
    { onRetry: options?.onRetry }
  );
}

export async function loginAsGuestRemote(options = {}) {
  return withColdStartRetry(
    async () => {
      const res = await apiClient.post(
        '/api/auth/guest',
        {},
        { timeout: TIMEOUT_AUTH_MS }
      );
      return res.data;
    },
    { onRetry: options?.onRetry }
  );
}

export async function fetchCurrentUserRemote() {
  return withColdStartRetry(async () => {
    const res = await apiClient.get('/api/auth/me');
    return res.data;
  });
}

export async function fetchAuthConfigRemote() {
  return withColdStartRetry(
    async () => {
      const res = await apiClient.get('/api/auth/config', { timeout: 25000 });
      return res.data;
    },
    { delaysMs: [2000, 4000, 6000] }
  );
}

export async function restoreAuthSessionRemote() {
  return withColdStartRetry(
    async () => {
      const res = await apiClient.post('/api/auth/refresh', null, {
        _skipAuthRefresh: true,
        timeout: TIMEOUT_AUTH_MS,
      });
      setAuthTokens(res.data.access_token);
      return res.data.user;
    },
    { delaysMs: [2000, 4000] }
  );
}

export async function logoutUserRemote() {
  const res = await apiClient.post('/api/auth/logout');
  return res.data;
}

export async function fetchProjectIntelligenceRemote(projectId) {
  const res = await apiClient.get(
    `/api/projects/${encodeURIComponent(projectId)}/intelligence`
  );
  return res.data;
}

export async function reviewRequirementRemote(projectId, reqId, decision, note = '') {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/requirements/${encodeURIComponent(reqId)}/review`,
    { decision, note }
  );
  return res.data;
}

function encodeFilePath(filePath) {
  return filePath
    .split('/')
    .map((segment) => encodeURIComponent(segment))
    .join('/');
}

export async function checkBackendHealth() {
  const res = await apiClient.get('/api/health');
  return res.data;
}

export async function fetchSystemCapabilities() {
  const res = await apiClient.get('/api/system/capabilities');
  return res.data;
}

export async function fetchSystemDiagnostics(refresh = false) {
  const res = await apiClient.get('/api/system/diagnostics', {
    params: refresh ? { refresh: true } : {},
    timeout: 35000,
  });
  return res.data;
}

export async function probeMcpServersRemote(refresh = true) {
  const res = await apiClient.get('/api/system/mcp', {
    params: { refresh },
    timeout: 35000,
  });
  return res.data;
}

export async function fetchAvailableModelsRemote() {
  const res = await apiClient.get('/api/system/models', { timeout: 20000 });
  return res.data;
}

export async function probeModelInferenceRemote(model = null) {
  const res = await apiClient.post(
    '/api/system/models/probe',
    { model: model || null },
    { timeout: 30000 }
  );
  return res.data;
}

export async function fetchSuggestedActionsRemote(projectId) {
  const res = await apiClient.get(
    `/api/projects/${encodeURIComponent(projectId)}/suggested-actions`
  );
  return res.data;
}

export async function fetchAgentStatus() {
  const res = await apiClient.get('/api/agent/status');
  return res.data;
}

export async function searchProjectKnowledgeRemote(query, projectId = null) {
  const res = await apiClient.get('/api/agent/search', {
    params: { q: query, ...(projectId ? { project_id: projectId } : {}) },
  });
  return res.data;
}

export async function fetchProjectAgentMessages(projectId) {
  const res = await apiClient.get(`/api/projects/${projectId}/agent/messages`);
  return res.data;
}

export async function runProjectAgentRemote(projectId, message, history = []) {
  const res = await apiClient.post(
    `/api/projects/${projectId}/agent`,
    { message, history },
    { timeout: 150000 }
  );
  return res.data;
}

export async function buildFromBriefRemote(
  projectId,
  { message = null, buildId = null, mode = 'verified' } = {}
) {
  const res = await apiClient.post(
    `/api/projects/${projectId}/build`,
    { message: message || null, build_id: buildId || null, mode },
    { timeout: 180000 }
  );
  return res.data;
}

export async function chatWithCodeAgentRemote({
  message,
  projectId,
  linkedProjectId,
  history,
  preferredModel = null,
  agentMode = null,
}) {
  const res = await apiClient.post(
    '/api/agent/chat',
    {
      message,
      project_id: projectId || null,
      linked_project_id: linkedProjectId || null,
      history: history || [],
      preferred_model: preferredModel && preferredModel !== 'auto' ? preferredModel : null,
      agent_mode: agentMode || null,
    },
    { timeout: TIMEOUT_CODE_CHAT_MS }
  );
  return res.data;
}

export async function fetchAgentBuilds(linkedProjectId = null) {
  const res = await apiClient.get('/api/agent/builds', {
    params: linkedProjectId ? { linked_project_id: linkedProjectId } : {},
  });
  return res.data;
}

export async function initAgentBuildWorkspaceRemote({
  linkedProjectId = null,
  title = null,
} = {}) {
  const res = await apiClient.post('/api/agent/builds/init', {
    linked_project_id: linkedProjectId || null,
    title: title || null,
  });
  return res.data;
}

export async function fetchAgentBuildById(buildId) {
  const res = await apiClient.get(`/api/agent/builds/${encodeURIComponent(buildId)}`);
  return res.data;
}

export async function deleteAgentBuildRemote(buildId) {
  const res = await apiClient.delete(`/api/agent/builds/${encodeURIComponent(buildId)}`);
  return res.data;
}

export async function readGeneratedFileRemote(buildId, filePath) {
  const res = await apiClient.get(
    `/api/agent/builds/${encodeURIComponent(buildId)}/files/${encodeFilePath(filePath)}`
  );
  return res.data;
}

export async function writeGeneratedFileRemote(buildId, filePath, content) {
  const res = await apiClient.put(
    `/api/agent/builds/${encodeURIComponent(buildId)}/files/${encodeFilePath(filePath)}`,
    { content }
  );
  return res.data;
}

export async function createGeneratedFolderRemote(buildId, folderPath) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/folders`,
    { path: folderPath }
  );
  return res.data;
}

export async function renameGeneratedPathRemote(buildId, oldPath, newPath) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/rename`,
    { old_path: oldPath, new_path: newPath }
  );
  return res.data;
}

export async function deleteGeneratedFileRemote(buildId, filePath) {
  const res = await apiClient.delete(
    `/api/agent/builds/${encodeURIComponent(buildId)}/files/${encodeFilePath(filePath)}`
  );
  return res.data;
}

export function getAgentProjectZipUrl(projectId) {
  return `${getBackendBaseUrl()}/api/agent/projects/${encodeURIComponent(projectId)}/download`;
}

export async function fetchProjects() {
  return withColdStartRetry(async () => {
    const res = await apiClient.get('/api/projects');
    return res.data;
  });
}

export async function fetchProjectById(projectId) {
  const res = await apiClient.get(`/api/projects/${projectId}`);
  return res.data;
}

export async function createEmptyProjectRemote(name) {
  const idempotencyKey = `empty-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  return withColdStartRetry(async () => {
    const res = await apiClient.post(
      '/api/projects/empty',
      { name },
      { headers: { 'Idempotency-Key': idempotencyKey } }
    );
    return res.data;
  });
}

export async function discoverProjectPromptRemote(projectId, prompt, options = {}) {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/discover`,
    {
      prompt,
      preferred_model:
        options.preferredModel && options.preferredModel !== 'auto'
          ? options.preferredModel
          : null,
      agent_mode: options.agentMode || null,
    },
    { timeout: TIMEOUT_AI_DISCOVERY_MS }
  );
  return {
    ...res.data,
    _model_used: res.headers?.['x-briefmind-model'] || '',
    _fallback_from: res.headers?.['x-briefmind-fallback'] || '',
  };
}

export async function analyzePromptRemote({
  prompt,
  title,
  domainHint,
  pmOwner,
  engLead,
  preferredModel = null,
  agentMode = null,
}) {
  const res = await apiClient.post(
    '/api/projects/analyze',
    {
      prompt,
      title: title || null,
      domain_hint: domainHint || null,
      pm_owner: pmOwner,
      eng_lead: engLead,
      preferred_model: preferredModel && preferredModel !== 'auto' ? preferredModel : null,
      agent_mode: agentMode || null,
    },
    { timeout: TIMEOUT_AI_DISCOVERY_MS }
  );
  return {
    ...res.data,
    _model_used: res.headers?.['x-briefmind-model'] || '',
    _fallback_from: res.headers?.['x-briefmind-fallback'] || '',
  };
}

export async function deleteProjectRemote(projectId) {
  const res = await apiClient.delete(`/api/projects/${projectId}`);
  return res.data;
}

export async function answerQuestionRemote(
  projectId,
  questionId,
  answer,
  saveOnly = false,
  options = {}
) {
  const res = await apiClient.post(
    `/api/projects/${projectId}/answer${saveOnly ? "?save_only=true" : "?save_first=true"}`,
    {
      question_id: questionId,
      answer,
      preferred_model:
        options.preferredModel && options.preferredModel !== 'auto'
          ? options.preferredModel
          : null,
      agent_mode: options.agentMode || null,
    },
    { timeout: TIMEOUT_AI_DISCOVERY_MS }
  );
  return {
    ...res.data,
    _model_used: res.headers?.['x-briefmind-model'] || '',
    _fallback_from: res.headers?.['x-briefmind-fallback'] || '',
  };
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
  const res = await apiClient.post(
    `/api/projects/${projectId}/compile`,
    { allow_open_gaps: allowOpenGaps },
    { timeout: 120000 }
  );
  return res.data;
}

export async function updateSectionRemote(projectId, sectionKey, content) {
  const res = await apiClient.put(
    `/api/projects/${projectId}/sections/${sectionKey}`,
    { content }
  );
  return res.data;
}

export async function updateProjectMetaRemote(projectId, patch) {
  const res = await apiClient.patch(`/api/projects/${projectId}`, patch);
  return res.data;
}

export function getPdfExportUrl(projectId) {
  return `${getBackendBaseUrl()}/api/projects/${projectId}/export/pdf`;
}

export function getMarkdownExportUrl(projectId) {
  return `${getBackendBaseUrl()}/api/projects/${projectId}/export/markdown`;
}

export async function fetchBriefVersionsRemote(projectId) {
  const res = await apiClient.get(
    `/api/projects/${encodeURIComponent(projectId)}/brief/versions`
  );
  return res.data;
}

export async function createBriefVersionRemote(projectId, note = '') {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/brief/versions`,
    { note }
  );
  return res.data;
}

export async function restoreBriefVersionRemote(projectId, versionId) {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/brief/versions/${encodeURIComponent(versionId)}/restore`
  );
  return res.data;
}

export async function startEngineeringPipelineRemote(
  projectId,
  { executeInSandbox = true, maxRepairAttempts = 2 } = {}
) {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/pipeline/start`,
    {
      execute_in_sandbox: executeInSandbox,
      max_repair_attempts: maxRepairAttempts,
    }
  );
  return res.data;
}

export function getPipelineStreamUrl(jobId) {
  return `${getBackendBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}/stream`;
}

export function getPipelineDeliveryZipUrl(jobId) {
  return `${getBackendBaseUrl()}/api/jobs/${encodeURIComponent(jobId)}/delivery.zip`;
}

export async function fetchPipelineJobRemote(jobId) {
  const res = await apiClient.get(`/api/jobs/${encodeURIComponent(jobId)}`);
  return res.data;
}

export async function fetchBuildProcessStatusRemote(buildId) {
  const res = await apiClient.get(
    `/api/agent/builds/${encodeURIComponent(buildId)}/process`
  );
  return res.data;
}

export async function startBuildProcessRemote(buildId) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/process/start`,
    {},
    { timeout: 180000 }
  );
  return res.data;
}

export async function stopBuildProcessRemote(buildId) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/process/stop`
  );
  return res.data;
}

export async function restartBuildProcessRemote(buildId) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/process/restart`,
    {},
    { timeout: 180000 }
  );
  return res.data;
}

export function getBuildPreviewUrl(buildId) {
  return `${getBackendBaseUrl()}/api/agent/builds/${encodeURIComponent(buildId)}/preview/`;
}

export function getBuildPreviewPortUrl(buildId, port, subpath = '') {
  const cleanSub = String(subpath || '').replace(/^\/+/, '');
  return `${getBackendBaseUrl()}/api/agent/builds/${encodeURIComponent(buildId)}/preview-port/${encodeURIComponent(port)}/${cleanSub}`;
}

export async function issueBuildPreviewAccessRemote(buildId) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/preview/access`,
    {},
    { withCredentials: true }
  );
  return res.data;
}

export async function createBuildTerminalAccessRemote(buildId) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/terminal/access`,
    {}
  );
  return res.data;
}

export function getBuildTerminalWsUrl(buildId, ticket = null, options = {}) {
  const protocol = options.protocol || 'v2';
  const params = new URLSearchParams();
  if (protocol) {
    params.set('protocol', protocol);
  }
  // In v2 mode tickets are sent as the first authenticated WS message, never in URLs.
  if (protocol !== 'v2' && ticket) {
    params.set('ticket', ticket);
  }
  const qs = params.toString() ? `?${params.toString()}` : '';
  return buildWebSocketUrl(`/api/agent/builds/${encodeURIComponent(buildId)}/terminal${qs}`);
}

export async function listTerminalSessionsRemote(buildId) {
  const res = await apiClient.get(
    `/api/agent/builds/${encodeURIComponent(buildId)}/terminal/sessions`
  );
  return res.data;
}

export async function createTerminalSessionRemote(buildId, payload = {}) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/terminal/sessions`,
    payload
  );
  return res.data;
}

export async function syncTerminalWorkspaceRemote(buildId) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/terminal/sync`,
    {}
  );
  return res.data;
}

export async function deleteTerminalSessionRemote(buildId, sessionId) {
  const res = await apiClient.delete(
    `/api/agent/builds/${encodeURIComponent(buildId)}/terminal/sessions/${encodeURIComponent(sessionId)}`
  );
  return res.data;
}

export async function listAllUserTerminalSessionsRemote(buildId = null) {
  const res = await apiClient.get('/api/terminal/sessions', {
    params: buildId ? { build_id: buildId } : {},
  });
  return res.data;
}

export async function cleanupUserTerminalSessionsRemote(closeDetached = false) {
  const res = await apiClient.post('/api/terminal/sessions/cleanup', {
    close_detached: Boolean(closeDetached),
  });
  return res.data;
}

export async function deleteUserTerminalSessionRemote(sessionId) {
  const res = await apiClient.delete(
    `/api/terminal/sessions/${encodeURIComponent(sessionId)}`
  );
  return res.data;
}

export async function fetchVerificationReportRemote(projectId, buildId = null) {
  const res = await apiClient.get(
    `/api/projects/${encodeURIComponent(projectId)}/verification-report`,
    { params: buildId ? { build_id: buildId } : {} }
  );
  return res.data;
}

export async function runProjectVerificationRemote(
  projectId,
  { buildId = null, ensureRunning = false } = {}
) {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/verify`,
    { build_id: buildId || null, ensure_running: Boolean(ensureRunning) },
    { timeout: 240000 }
  );
  return res.data;
}

export function getVerificationReportExportUrl(projectId, format = 'markdown', buildId = null) {
  const params = new URLSearchParams({ format });
  if (buildId) params.set('build_id', buildId);
  return `${getBackendBaseUrl()}/api/projects/${encodeURIComponent(projectId)}/verification-report/export?${params.toString()}`;
}

export async function analyzeChangeImpactRemote(projectId, changeRequest, buildId = null) {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/impact-analysis`,
    { change_request: changeRequest, build_id: buildId || null }
  );
  return res.data;
}

export async function fetchWorkspacePlanRemote(buildId) {
  const res = await apiClient.get(
    `/api/agent/builds/${encodeURIComponent(buildId)}/workspace/plan`
  );
  return res.data;
}

export async function selectWorkspacePlanRemote(buildId, candidateId, revisionHash = null) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/workspace/plan`,
    { candidate_id: candidateId, revision_hash: revisionHash }
  );
  return res.data;
}

export async function fetchLivePreviewStatusRemote(buildId) {
  const res = await apiClient.get(
    `/api/agent/builds/${encodeURIComponent(buildId)}/preview/live/status`
  );
  return res.data;
}

export async function startLivePreviewRemote(buildId, options = {}) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/preview/live/start`,
    {
      candidate_id: options.candidateId || null,
      prefer_private_browser: options.preferPrivateBrowser ?? null,
      force_restart: Boolean(options.forceRestart),
      auto_repair: options.autoRepair ?? true,
    },
    { timeout: 240000 }
  );
  return res.data;
}

export async function stopLivePreviewRemote(buildId) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/preview/live/stop`,
    {}
  );
  return res.data;
}

export function getPreviewViewerWsUrl(buildId) {
  return buildWebSocketUrl(`/api/agent/builds/${encodeURIComponent(buildId)}/preview/viewer`);
}

export async function fetchBuildChangesRemote(buildId) {
  const res = await apiClient.get(
    `/api/agent/builds/${encodeURIComponent(buildId)}/changes`
  );
  return res.data;
}

export async function createBuildSnapshotRemote(buildId, label = 'checkpoint') {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/snapshot`,
    null,
    { params: { label } }
  );
  return res.data;
}

export async function revertBuildFileRemote(buildId, path) {
  const res = await apiClient.post(
    `/api/agent/builds/${encodeURIComponent(buildId)}/revert`,
    { path }
  );
  return res.data;
}

export async function fetchAgentTasksRemote(projectId = null) {
  const res = await apiClient.get('/api/tasks', {
    params: projectId ? { project_id: projectId } : {},
    timeout: TIMEOUT_TASK_POLL_MS,
  });
  return res.data;
}

export async function fetchAgentTaskRemote(taskId) {
  const res = await apiClient.get(`/api/tasks/${encodeURIComponent(taskId)}`, {
    timeout: TIMEOUT_TASK_POLL_MS,
  });
  return res.data;
}

export async function createAgentTaskRemote(payload) {
  const res = await apiClient.post('/api/tasks', payload);
  return res.data;
}

export async function approveAgentTaskRemote(taskId) {
  const res = await apiClient.post(`/api/tasks/${encodeURIComponent(taskId)}/approve`);
  return res.data;
}

export async function cancelAgentTaskRemote(taskId) {
  const res = await apiClient.post(`/api/tasks/${encodeURIComponent(taskId)}/cancel`);
  return res.data;
}

export async function approveRequirementSummaryRemote(projectId, note = '') {
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/approve-summary`,
    { confirmed_by_user: true, note }
  );
  return res.data;
}

export async function autonomousBuildRemote(
  projectId,
  {
    buildId = null,
    message = null,
    startPreview = true,
    idempotencyKey = null,
    preferredModel = null,
    agentMode = null,
  } = {}
) {
  const headers = idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {};
  const res = await apiClient.post(
    `/api/projects/${encodeURIComponent(projectId)}/autonomous-build`,
    {
      build_id: buildId || null,
      message: message || null,
      start_preview: startPreview,
      idempotency_key: idempotencyKey || null,
      preferred_model: preferredModel && preferredModel !== 'auto' ? preferredModel : null,
      agent_mode: agentMode || null,
    },
    { timeout: TIMEOUT_BUILD_SUBMIT_MS, headers }
  );
  return res.data;
}

export async function fetchProjectArtifactsRemote(projectId) {
  const res = await apiClient.get(
    `/api/projects/${encodeURIComponent(projectId)}/artifacts`
  );
  return res.data;
}

export async function watchBuildFiles(buildId, signal, onSnapshot) {
  const res = await apiClient.get(`/api/agent/builds/${encodeURIComponent(buildId)}/file-updates`, {
    adapter: 'fetch', responseType: 'stream', timeout: 0, signal,
  });
  const reader = res.data.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  try {
    while (!signal.aborted) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let end;
      while ((end = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, end);
        buffer = buffer.slice(end + 1);
        if (line && !signal.aborted) onSnapshot(JSON.parse(line));
      }
    }
  } finally {
    reader.releaseLock();
  }
}
