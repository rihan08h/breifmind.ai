import { useState } from 'react';
import {
  CheckCircle2,
  Code2,
  Download,
  FileText,
  Globe,
  Plus,
  ShieldCheck,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import { getPdfExportUrl, getVerificationReportExportUrl } from '../services/api';
import AgentPanel from './AgentPanel';
import PreviewView from '../features/PreviewView';
import VerificationReportView from '../features/VerificationReportView';

const JOURNEY_STEPS = [
  { id: 'describe', label: '1. Describe' },
  { id: 'clarify', label: '2. Clarify' },
  { id: 'approve', label: '3. Approve' },
  { id: 'generate', label: '4. Generate' },
  { id: 'verify', label: '5. Verify' },
  { id: 'preview', label: '6. Preview' },
];

export default function ProductModeView({ onSwitchProject }) {
  const projects = useAppStore((s) => s.projects);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const intelligenceByProject = useAppStore((s) => s.intelligenceByProject);
  const wb = useWorkbenchStore();

  const [rightTab, setRightTab] = useState('preview'); // 'preview' | 'report'

  const activeProject = projects.find((p) => p.id === activeProjectId) || null;
  const intel = activeProject ? intelligenceByProject[activeProject.id] : null;
  const hasPrompt = Boolean(activeProject?.original_prompt);
  const openQuestions = (activeProject?.questions || []).filter((q) => !q.answered).length;
  const approved = Boolean(intel?.validation_gate?.development_ready);
  const hasFiles = wb.buildFiles.length > 0;
  const previewReady = Boolean(wb.runtimeStatus?.running && wb.runtimeStatus?.preview_healthy);

  const currentStepIdx = !hasPrompt
    ? 0
    : openQuestions > 0
      ? 1
      : !approved
        ? 2
        : !hasFiles
          ? 3
          : !previewReady
            ? 4
            : 5;

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden bg-[var(--bm-bg)]">
      {/* Guided Journey Stepper Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {JOURNEY_STEPS.map((step, idx) => {
            const done = idx < currentStepIdx || (idx === 5 && previewReady);
            const current = idx === currentStepIdx && !done;
            return (
              <div key={step.id} className="flex items-center gap-1.5">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px] font-medium ${
                    done
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                      : current
                        ? 'border-[var(--bm-accent)] bg-[var(--bm-accent-subtle)] text-[var(--bm-accent)]'
                        : 'border-[var(--bm-border)] bg-[var(--bm-editor)] text-[var(--bm-text-muted)]'
                  }`}
                >
                  {done && <CheckCircle2 className="h-3.5 w-3.5" />}
                  {step.label}
                </span>
                {idx < JOURNEY_STEPS.length - 1 && (
                  <span className="text-[var(--bm-text-muted)]">→</span>
                )}
              </div>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => wb.setNewProjectModalOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)]"
          >
            <Plus className="h-3.5 w-3.5" />
            New App
          </button>
          {activeProject && (
            <>
              <a
                href={getPdfExportUrl(activeProject.id)}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
              >
                <FileText className="h-3.5 w-3.5" />
                Brief PDF
              </a>
              <a
                href={getVerificationReportExportUrl(activeProject.id, 'markdown', wb.activeBuildId)}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-border)] bg-[var(--bm-editor)] px-2.5 py-1.5 text-[12px] text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
              >
                <Download className="h-3.5 w-3.5" />
                Report
              </a>
            </>
          )}
          <button
            type="button"
            onClick={() => wb.setUiMode('developer')}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--bm-accent)]/40 bg-[var(--bm-accent-subtle)] px-2.5 py-1.5 text-[12px] font-semibold text-[var(--bm-accent)] hover:bg-[var(--bm-accent)] hover:text-white"
          >
            <Code2 className="h-3.5 w-3.5" />
            Developer Mode
          </button>
        </div>
      </div>

      {/* Two-column Product Workspace: Guided Assistant + Live Preview / Verification Report */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="flex min-h-0 shrink-0 border-r border-[var(--bm-border)]">
          <AgentPanel
            key={`product-${activeProjectId || 'empty'}`}
            onSwitchProject={onSwitchProject}
          />
        </div>

        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <div className="flex h-[38px] shrink-0 items-center justify-between border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-3.5">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setRightTab('preview')}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1 text-[12.5px] font-medium transition-colors ${
                  rightTab === 'preview'
                    ? 'bg-[var(--bm-active-row)] text-[var(--bm-text-bright)]'
                    : 'text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
                }`}
              >
                <Globe className="h-3.5 w-3.5 text-[var(--bm-accent)]" />
                Live Application Preview
              </button>
              <button
                type="button"
                onClick={() => setRightTab('report')}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1 text-[12.5px] font-medium transition-colors ${
                  rightTab === 'report'
                    ? 'bg-[var(--bm-active-row)] text-[var(--bm-text-bright)]'
                    : 'text-[var(--bm-text-secondary)] hover:bg-[var(--bm-hover)]'
                }`}
              >
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                Verification &amp; Coverage Report
              </button>
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-hidden">
            {rightTab === 'preview' ? (
              <PreviewView buildId={wb.activeBuildId} />
            ) : (
              <VerificationReportView projectId={activeProjectId} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
