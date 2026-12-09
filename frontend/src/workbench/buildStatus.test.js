import { describe, expect, it } from 'vitest';
import { getBuildStatusMessage, shouldShowBuildStatus } from './buildStatus';

describe('build status messaging', () => {
  it('does not show a green readiness card for failed generation', () => {
    expect(
      shouldShowBuildStatus({
        activeProject: { id: 'project-1' },
        activeQuestion: null,
        developmentReady: true,
        busy: false,
        buildState: 'failed',
      })
    ).toBe(false);
  });

  it('does not describe unverified files as a verified application', () => {
    expect(
      getBuildStatusMessage({
        applicationReady: false,
        hasBuiltApp: true,
        runtimeStatus: null,
      })
    ).toBe('Generated files exist; application readiness is not verified');
  });
});
