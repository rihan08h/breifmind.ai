import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';
import {
  DEFAULT_12_SECTION_TEMPLATE,
  INITIAL_PROJECTS,
} from '../data/seedData';
import {
  analyzePromptRemote,
  answerQuestionRemote,
  compileBriefRemote,
  createRequirementRemote,
  deleteProjectRemote,
  fetchProjectById,
  fetchProjects,
  getBackendBaseUrl,
  resolveConflictRemote,
  updateRequirementRemote,
  updateSectionRemote,
} from '../services/api';

const DEFAULT_PAGE_PREFS = {
  fontFamily: 'sans',
  fontSize: 'normal',
  pageWidth: 'normal',
  showCoverImage: false,
  showPageTitleIcon: true,
  showSubtitle: true,
  showAuthor: true,
  showContributors: false,
  showDate: true,
  showPageOutline: true,
  showSubpages: false,
};

function computeLocalClarity(project) {
  const total = project.requirements.length;
  if (total === 0) return 0;
  const confirmed = project.requirements.filter(
    (r) => r.status === 'CONFIRMED'
  ).length;
  const unresolvedConflicts = project.conflicts.filter((c) => !c.resolved).length;
  const pct = Math.round((confirmed / total) * 100) - unresolvedConflicts * 15;
  return Math.max(5, Math.min(100, pct));
}

function createOfflineProject(prompt, title, domainHint, pmOwner, engLead) {
  const lower = prompt.toLowerCase();
  const domain =
    domainHint ||
    (lower.includes('food') || lower.includes('restaurant')
      ? 'Food Delivery'
      : lower.includes('shop') || lower.includes('cart') || lower.includes('ecommerce')
      ? 'E-Commerce'
      : 'SaaS Web App');
  const id = `local-${Date.now()}`;
  const today = new Date().toISOString().slice(0, 10);
  const req1 = {
    id: `req-${Date.now()}-1`,
    code: 'CONF-1',
    category: 'Core Workflow',
    statement: `Primary intake scope: "${prompt.trim()}"`,
    rationale: 'Explicitly stated in client intake prompt.',
    status: 'CONFIRMED',
    provenance: 'Client Stated',
    source_turn: 1,
    is_blocker: false,
    approved: true,
  };
  const req2 = {
    id: `req-${Date.now()}-2`,
    code: 'GAP-1',
    category: 'Authentication',
    statement: 'User authentication & role access method not specified.',
    rationale: 'Domain blueprint blocker (offline fallback).',
    status: 'MISSING',
    provenance: 'Unresolved Gap',
    source_turn: 1,
    is_blocker: true,
    approved: false,
  };
  const req3 = {
    id: `req-${Date.now()}-3`,
    code: 'ASM-1',
    category: 'Admin Controls',
    statement: 'Admin moderation & reporting portal.',
    rationale: 'AI Assumption — verify in Validation Gate.',
    status: 'UNVERIFIED',
    provenance: 'AI Assumption',
    source_turn: 1,
    is_blocker: false,
    approved: false,
  };
  const proj = {
    id,
    title: title || `${domain} Project Brief`,
    domain,
    original_prompt: prompt.trim(),
    pm_owner: pmOwner || '@Paula',
    eng_lead: engLead || '@Edward',
    stage: 'INTERVIEW',
    clarity_score: 33,
    turn_count: 1,
    created_at: today,
    updated_at: today,
    requirements: [req1, req2, req3],
    questions: [
      {
        id: `q-${Date.now()}`,
        target_req_id: req2.id,
        category: 'Authentication',
        prompt: 'How should users sign in and access the platform?',
        options: [
          'Email & Password only',
          'Google OAuth + Email/Password',
          'Public Guest Checkout + Optional Account',
          'Private Invite-Only Access',
        ],
        allow_custom: true,
        answered: false,
        selected_option: null,
      },
    ],
    conflicts: [],
    sections: [],
  };
  proj.clarity_score = computeLocalClarity(proj);
  return proj;
}

export const useAppStore = create(
  persist(
    (set, get) => ({
      projects: INITIAL_PROJECTS,
      activeProjectId: INITIAL_PROJECTS[0].id,
      backendStatus: 'unknown', // 'online' | 'offline' | 'unknown'
      apiBaseUrl: getBackendBaseUrl(),
      pagePrefs: DEFAULT_PAGE_PREFS,

      setActiveProjectId: (id) => set({ activeProjectId: id }),

      setApiBaseUrl: (url) => {
        const clean = url.trim().replace(/\/$/, '');
        localStorage.setItem('lumiq_api_base_url', clean);
        set({ apiBaseUrl: clean });
      },

      updatePagePrefs: (patch) =>
        set((state) => ({
          pagePrefs: { ...state.pagePrefs, ...patch },
        })),

      upsertProject: (project) =>
        set((state) => {
          const exists = state.projects.some((p) => p.id === project.id);
          return {
            projects: exists
              ? state.projects.map((p) => (p.id === project.id ? project : p))
              : [project, ...state.projects],
            activeProjectId: project.id,
          };
        }),

      syncProjectsFromBackend: async () => {
        try {
          const summaries = await fetchProjects();
          if (Array.isArray(summaries) && summaries.length > 0) {
            const fullRecords = await Promise.all(
              summaries.map((s) => fetchProjectById(s.id))
            );
            set((state) => {
              const remoteIds = new Set(fullRecords.map((r) => r.id));
              const localOnly = state.projects.filter(
                (p) => !remoteIds.has(p.id)
              );
              return {
                projects: [...fullRecords, ...localOnly],
                backendStatus: 'online',
              };
            });
          } else {
            set({ backendStatus: 'online' });
          }
        } catch {
          set({ backendStatus: 'offline' });
        }
      },

      analyzePrompt: async ({ prompt, title, domainHint, pmOwner, engLead }) => {
        try {
          const remoteProject = await analyzePromptRemote({
            prompt,
            title,
            domainHint,
            pmOwner,
            engLead,
          });
          set({ backendStatus: 'online' });
          get().upsertProject(remoteProject);
          return { project: remoteProject, mode: 'backend' };
        } catch {
          set({ backendStatus: 'offline' });
          const localProject = createOfflineProject(
            prompt,
            title,
            domainHint,
            pmOwner,
            engLead
          );
          get().upsertProject(localProject);
          return { project: localProject, mode: 'localStorage' };
        }
      },

      answerQuestion: async (projectId, questionId, answer) => {
        const current = get().projects.find((p) => p.id === projectId);
        if (!current) return null;

        try {
          if (!projectId.startsWith('local-') && !projectId.startsWith('demo-')) {
            const updated = await answerQuestionRemote(
              projectId,
              questionId,
              answer
            );
            set({ backendStatus: 'online' });
            get().upsertProject(updated);
            return updated;
          }
        } catch {
          set({ backendStatus: 'offline' });
        }

        // Local state machine fallback
        const q = current.questions.find((item) => item.id === questionId);
        if (!q) return current;
        const nextTurn = current.turn_count + 1;
        const updatedQuestions = current.questions.map((item) =>
          item.id === questionId
            ? { ...item, answered: true, selected_option: answer }
            : item
        );
        const updatedReqs = current.requirements.map((r) =>
          r.id === q.target_req_id
            ? {
                ...r,
                statement: `${q.category}: ${answer}`,
                status: 'CONFIRMED',
                provenance: 'Clarified in Q&A',
                source_turn: nextTurn,
                is_blocker: false,
                approved: true,
              }
            : r
        );
        const nextProject = {
          ...current,
          turn_count: nextTurn,
          questions: updatedQuestions,
          requirements: updatedReqs,
          stage: updatedQuestions.every((item) => item.answered)
            ? 'VALIDATION'
            : 'INTERVIEW',
          updated_at: new Date().toISOString().slice(0, 10),
        };
        nextProject.clarity_score = computeLocalClarity(nextProject);
        get().upsertProject(nextProject);
        return nextProject;
      },

      updateRequirement: async (projectId, reqId, patch) => {
        const current = get().projects.find((p) => p.id === projectId);
        if (!current) return null;

        try {
          if (!projectId.startsWith('local-') && !projectId.startsWith('demo-')) {
            const updated = await updateRequirementRemote(projectId, reqId, patch);
            set({ backendStatus: 'online' });
            get().upsertProject(updated);
            return updated;
          }
        } catch {
          set({ backendStatus: 'offline' });
        }

        const updatedReqs = current.requirements.map((r) => {
          if (r.id !== reqId) return r;
          const merged = { ...r, ...patch };
          if (patch.approved && (merged.status === 'UNVERIFIED' || merged.status === 'MISSING')) {
            merged.status = 'CONFIRMED';
            merged.is_blocker = false;
          }
          return merged;
        });
        const nextProject = {
          ...current,
          requirements: updatedReqs,
          updated_at: new Date().toISOString().slice(0, 10),
        };
        nextProject.clarity_score = computeLocalClarity(nextProject);
        get().upsertProject(nextProject);
        return nextProject;
      },

      addRequirement: async (projectId, payload) => {
        const current = get().projects.find((p) => p.id === projectId);
        if (!current) return null;

        try {
          if (!projectId.startsWith('local-') && !projectId.startsWith('demo-')) {
            const updated = await createRequirementRemote(projectId, payload);
            set({ backendStatus: 'online' });
            get().upsertProject(updated);
            return updated;
          }
        } catch {
          set({ backendStatus: 'offline' });
        }

        const newReq = {
          id: `req-${Date.now()}`,
          code: payload.code || `REQ-${current.requirements.length + 1}`,
          category: payload.category || 'Functional',
          statement: payload.statement,
          rationale: payload.rationale || '',
          status: payload.status || 'CONFIRMED',
          provenance:
            payload.status === 'CONFIRMED' ? 'Client Stated' : 'Unresolved Gap',
          source_turn: current.turn_count,
          is_blocker: Boolean(payload.is_blocker),
          approved: payload.status === 'CONFIRMED',
        };
        const nextProject = {
          ...current,
          requirements: [...current.requirements, newReq],
        };
        nextProject.clarity_score = computeLocalClarity(nextProject);
        get().upsertProject(nextProject);
        return nextProject;
      },

      resolveConflict: async (projectId, conflictId, resolutionChoice, keepStatement) => {
        const current = get().projects.find((p) => p.id === projectId);
        if (!current) return null;

        try {
          if (!projectId.startsWith('local-') && !projectId.startsWith('demo-')) {
            const updated = await resolveConflictRemote(
              projectId,
              conflictId,
              resolutionChoice,
              keepStatement
            );
            set({ backendStatus: 'online' });
            get().upsertProject(updated);
            return updated;
          }
        } catch {
          set({ backendStatus: 'offline' });
        }

        const conflict = current.conflicts.find((c) => c.id === conflictId);
        if (!conflict) return current;

        const nextProject = {
          ...current,
          conflicts: current.conflicts.map((c) =>
            c.id === conflictId
              ? { ...c, resolved: true, resolution_choice: resolutionChoice }
              : c
          ),
          requirements: current.requirements.map((r) =>
            (r.id === conflict.node_a_id || r.id === conflict.node_b_id) &&
            r.status === 'CONFLICT'
              ? {
                  ...r,
                  status: 'CONFIRMED',
                  approved: true,
                  is_blocker: false,
                  statement: keepStatement || r.statement,
                }
              : r
          ),
        };
        nextProject.clarity_score = computeLocalClarity(nextProject);
        get().upsertProject(nextProject);
        return nextProject;
      },

      compileBrief: async (projectId, allowOpenGaps = true) => {
        const current = get().projects.find((p) => p.id === projectId);
        if (!current) return null;

        try {
          if (!projectId.startsWith('local-') && !projectId.startsWith('demo-')) {
            const updated = await compileBriefRemote(projectId, allowOpenGaps);
            set({ backendStatus: 'online' });
            get().upsertProject(updated);
            return updated;
          }
        } catch (err) {
          if (err?.response?.status === 400) {
            throw new Error(err.response.data?.detail || 'Validation gate blocked compile');
          }
          set({ backendStatus: 'offline' });
        }

        const unresolved = current.conflicts.filter((c) => !c.resolved);
        if (unresolved.length > 0) {
          throw new Error(
            'Resolve all requirement conflicts before compiling the verified brief.'
          );
        }

        const nextProject = {
          ...current,
          stage: 'COMPILED',
          sections: DEFAULT_12_SECTION_TEMPLATE(current),
          updated_at: new Date().toISOString().slice(0, 10),
        };
        nextProject.clarity_score = computeLocalClarity(nextProject);
        get().upsertProject(nextProject);
        return nextProject;
      },

      updateSectionContent: async (projectId, sectionKey, content) => {
        const current = get().projects.find((p) => p.id === projectId);
        if (!current) return;

        const nextProject = {
          ...current,
          sections: current.sections.map((s) =>
            s.key === sectionKey ? { ...s, content } : s
          ),
          updated_at: new Date().toISOString().slice(0, 10),
        };
        get().upsertProject(nextProject);

        if (!projectId.startsWith('local-') && !projectId.startsWith('demo-')) {
          try {
            await updateSectionRemote(projectId, sectionKey, content);
          } catch {
            // Keep local edit persisted in LocalStorage
          }
        }
      },

      updateProjectMeta: (projectId, patch) => {
        set((state) => ({
          projects: state.projects.map((p) =>
            p.id === projectId ? { ...p, ...patch } : p
          ),
        }));
      },

      deleteProject: async (projectId) => {
        if (!projectId.startsWith('local-') && !projectId.startsWith('demo-')) {
          try {
            await deleteProjectRemote(projectId);
          } catch {
            // ignore network error on delete
          }
        }
        set((state) => {
          const remaining = state.projects.filter((p) => p.id !== projectId);
          return {
            projects: remaining,
            activeProjectId:
              state.activeProjectId === projectId
                ? remaining[0]?.id || null
                : state.activeProjectId,
          };
        });
      },

      resetWorkspace: () => {
        set({
          projects: INITIAL_PROJECTS,
          activeProjectId: INITIAL_PROJECTS[0].id,
          pagePrefs: DEFAULT_PAGE_PREFS,
        });
      },
    }),
    {
      name: 'briefmind-workspace-storage',
      storage: createJSONStorage(() => localStorage),
    }
  )
);
