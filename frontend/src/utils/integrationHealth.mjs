export function normalizeBackendUrl(value) {
  const url = new URL(String(value || '').trim());
  if (
    !['http:', 'https:'].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  ) {
    throw new Error(
      'Enter an HTTP(S) backend URL without credentials, query parameters or fragments.'
    );
  }
  return url.href.replace(/\/+$/, '');
}

export function parseHealth(payload) {
  if (payload?.service !== 'briefmind-backend' || payload?.status !== 'ok') {
    throw new Error(
      'This endpoint did not return a valid BriefMind health response.'
    );
  }
  return payload;
}

export function summarizeRuntime(health, diagnostics) {
  if (!health) {
    return {
      provider: 'Unknown',
      model: 'Not checked',
      key: 'Not checked',
      sdk: 'Not checked',
      servers: [],
      database: 'Not checked',
      databaseLatencyMs: null,
    };
  }
  const ai = health.ai || {};
  const provider = diagnostics?.provider;
  const configured = provider?.configured ?? (Array.isArray(ai.configured_providers)
    ? ai.configured_providers.length > 0 : ai.gemini_configured);
  const mcpServers = Array.isArray(diagnostics?.mcp?.servers)
    ? diagnostics.mcp.servers
    : Array.isArray(health.mcp_servers)
      ? health.mcp_servers.map((name) => ({
          name: String(name),
          status: 'not_probed',
          tools: [],
        }))
      : [];

  return {
    provider:
      provider?.name || ai.configured_providers?.join(', ') ||
      (typeof ai.gemini_configured === 'boolean' ? 'Google Gemini' : 'Unknown'),
    model:
      provider?.active_model ||
      provider?.primary_model ||
      ai.primary_model ||
      'Not reported',
    key:
      configured === true
        ? 'Configured'
        : configured === false
          ? 'Missing'
          : 'Not reported',
    sdk:
      ai.agent_sdk_ready === true
        ? 'Ready'
        : ai.agent_sdk_ready === false
          ? 'Missing SDK'
          : 'Not reported',
    servers: mcpServers,
    database:
      diagnostics?.database?.status === 'query_ok'
        ? 'Query OK'
        : diagnostics?.database?.status === 'unavailable'
          ? 'Unavailable'
          : 'Not checked',
    databaseLatencyMs:
      typeof diagnostics?.database?.latency_ms === 'number'
        ? diagnostics.database.latency_ms
        : null,
  };
}

export function diagnosticReport({
  health,
  diagnostics,
  latencyMs,
  checkedAt,
  error,
  diagnosticsError,
  modelProbe,
}) {
  const summary = summarizeRuntime(health, diagnostics);
  return {
    checkedAt: checkedAt || null,
    health: health ? 'reachable' : error ? 'unavailable' : 'not_checked',
    latencyMs: health ? latencyMs : null,
    provider: summary.provider,
    model: summary.model,
    key: summary.key,
    sdk: summary.sdk,
    database: summary.database,
    databaseEngine: diagnostics?.database?.engine || 'Not reported',
    databaseLatencyMs: summary.databaseLatencyMs,
    mcpServers: summary.servers.map((s) => ({
      name: s.name,
      status: s.status,
      toolCount: Array.isArray(s.tools) ? s.tools.length : 0,
      latencyMs: s.latency_ms ?? null,
    })),
    modelProbe: modelProbe
      ? {
          model: modelProbe.model,
          status: modelProbe.status,
          latencyMs: modelProbe.latency_ms ?? null,
          promptTokens: modelProbe.prompt_tokens ?? null,
          outputTokens: modelProbe.output_tokens ?? null,
        }
      : null,
    packages: Object.fromEntries(
      Object.entries(diagnostics?.packages || {}).filter(
        ([, v]) => typeof v === 'boolean'
      )
    ),
    diagnosticsStatus: diagnostics
      ? 'received'
      : diagnosticsError
        ? 'unavailable'
        : 'not_checked',
  };
}
