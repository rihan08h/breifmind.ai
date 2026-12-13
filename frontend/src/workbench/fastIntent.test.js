import { it, expect } from 'vitest';
import { isBareGreeting } from './fastIntent';
import { summarizeRuntime } from '../utils/integrationHealth.mjs';

it('intercepts only empty-workspace greetings', () => {
  expect(isBareGreeting('Hi!', {})).toBe(true);
  expect(isBareGreeting('Hi, build a calculator', {})).toBe(false);
  for (const key of ['attachments', 'prompt', 'question', 'confirmation', 'build']) {
    expect(isBareGreeting('hey', { [key]: true })).toBe(false);
  }
});

it('reports a Groq-only backend', () => {
  const r = summarizeRuntime({ ai: { configured_providers: ['Groq'], gemini_configured: false } });
  expect(r.provider).toBe('Groq');
  expect(r.key).toBe('Configured');
});
