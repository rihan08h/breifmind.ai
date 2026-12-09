export function shouldShowBuildStatus({
  activeProject,
  activeQuestion,
  developmentReady,
  busy,
  buildState,
}) {
  return Boolean(
    activeProject &&
      !activeQuestion &&
      developmentReady &&
      !busy &&
      !['failed', 'cancelled'].includes(buildState)
  );
}

export function getBuildStatusMessage({ applicationReady, hasBuiltApp, runtimeStatus }) {
  if (applicationReady) return 'Application ready — ask for any changes below';
  if (hasBuiltApp && runtimeStatus) return 'Build generated; preview is not verified yet';
  if (hasBuiltApp) return 'Generated files exist; application readiness is not verified';
  return 'Requirements confirmed and ready to build';
}
