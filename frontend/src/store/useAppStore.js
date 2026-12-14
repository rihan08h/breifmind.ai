import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';
import {
  analyzePromptRemote,
  answerQuestionRemote,
  compileBriefRemote,
  createEmptyProjectRemote,
  createRequirementRemote,
  deleteProjectRemote,
  discoverProjectPromptRemote,
  fetchAgentStatus,
  fetchAuthConfigRemote,
  fetchProjectAgentMessages,
  fetchProjectById,
  fetchProjectIntelligenceRemote,
  fetchProjects,
  fetchSuggestedActionsRemote,
  fetchSystemCapabilities,
  getBackendBaseUrl,
  loginAsGuestRemote,
  loginUserRemote,
  registerUserRemote,
  restoreAuthSessionRemote,
  logoutUserRemote,
  resolveConflictRemote,
  reviewRequirementRemote,
  runProjectAgentRemote,
  setAuthTokens,
  updateProjectMetaRemote,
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

function getErrorMessage(error) {
  return (
    error?.response?.data?.detail ||
    error?.message ||
    'The backend request failed.'
  );
}

function throwBackendError(error, set) {
  set({
    backendStatus: error?.response ? 'online' : 'offline',
    backendError: getErrorMessage(error),
  });
  throw error;
}

export const useAppStore = create(
  persist(
    (set, get) => ({
      projects: [],
      activeProjectId: null,
      agentMessagesByProject: {},
      suggestedActionsByProject: {},
      intelligenceByProject: {},
      currentUser: null,
      authRequired: true,
      agentStatus: null,
      capabilities: null,
      backendStatus: 'unknown',
      backendError: '',
      isLoadingProjects: true,
      apiBaseUrl: getBackendBaseUrl(),
      pagePrefs: DEFAULT_PAGE_PREFS,

      setActiveProjectId: (id) => set({ activeProjectId: id }),

      setApiBaseUrl: (url) => {
        const clean = url.trim().replace(/\/$/, '');
        localStorage.setItem('lumiq_api_base_url', clean);
        set({ apiBaseUrl: clean, backendError: '' });
      },

      updatePagePrefs: (patch) =>
        set((state) => ({
          pagePrefs: { ...state.pagePrefs, ...patch },
        })),

      upsertProject: (project) =>
        set((state) => {
          const exists = state.projects.some((item) => item.id === project.id);
          return {
            projects: exists
              ? state.projects.map((item) =>
                  item.id === project.id ? project : item
                )
              : [project, ...state.projects],
            activeProjectId: project.id,
            backendStatus: 'online',
            backendError: '',
          };
        }),

      loadCurrentUser: async () => {
        try {
          const user = await restoreAuthSessionRemote();
          set({ currentUser: user });
          return user;
        } catch {
          setAuthTokens(null);
          set({ currentUser: null });
          return null;
        }
      },

      loadAuthConfig: async () => {
        try {
          const config = await fetchAuthConfigRemote();
          set({ authRequired: config.auth_required === true });
          return config.auth_required === true;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      loginUser: async (credentials, options = {}) => {
        const res = await loginUserRemote(credentials, options);
        setAuthTokens(res.access_token);
        set({ currentUser: res.user });
        return res.user;
      },

      registerUser: async (payload, options = {}) => {
        const res = await registerUserRemote(payload, options);
        setAuthTokens(res.access_token);
        set({ currentUser: res.user });
        return res.user;
      },

      continueAsGuest: async (options = {}) => {
        const res = await loginAsGuestRemote(options);
        setAuthTokens(res.access_token);
        set({ currentUser: res.user });
        return res.user;
      },

      logoutUser: async () => {
        let logoutError = '';
        try {
          await logoutUserRemote();
        } catch (error) {
          logoutError = `Could not revoke the server session: ${getErrorMessage(error)}`;
        } finally {
          setAuthTokens(null);
          set({
            currentUser: null,
            projects: [],
            activeProjectId: null,
            agentMessagesByProject: {},
            suggestedActionsByProject: {},
            intelligenceByProject: {},
            backendError: logoutError,
          });
        }
      },

      expireAuthSession: () => {
        setAuthTokens(null);
        set({
          currentUser: null,
          projects: [],
          activeProjectId: null,
          agentMessagesByProject: {},
          suggestedActionsByProject: {},
          intelligenceByProject: {},
        });
      },

      loadProjectIntelligence: async (projectId) => {
        if (!projectId) return null;
        try {
          const intel = await fetchProjectIntelligenceRemote(projectId);
          set((state) => ({
            intelligenceByProject: {
              ...state.intelligenceByProject,
              [projectId]: intel,
            },
          }));
          return intel;
        } catch {
          return null;
        }
      },

      reviewRequirement: async (projectId, reqId, decision, note = '') => {
        try {
          const res = await reviewRequirementRemote(projectId, reqId, decision, note);
          if (res.project) get().upsertProject(res.project);
          if (res.intelligence) {
            set((state) => ({
              intelligenceByProject: {
                ...state.intelligenceByProject,
                [projectId]: res.intelligence,
              },
            }));
          }
          return res;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      loadCapabilities: async () => {
        try {
          const capabilities = await fetchSystemCapabilities();
          set({ capabilities, backendStatus: 'online', backendError: '' });
          return capabilities;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      loadSuggestedActions: async (projectId) => {
        if (!projectId) return [];
        try {
          const res = await fetchSuggestedActionsRemote(projectId);
          const actions = Array.isArray(res?.actions) ? res.actions : [];
          set((state) => ({
            suggestedActionsByProject: {
              ...state.suggestedActionsByProject,
              [projectId]: actions,
            },
          }));
          return actions;
        } catch {
          return [];
        }
      },

      loadAgentStatus: async () => {
        try {
          const status = await fetchAgentStatus();
          set({ agentStatus: status, backendStatus: 'online', backendError: '' });
          return status;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      loadProjectAgentMessages: async (projectId) => {
        if (!projectId) return [];
        try {
          const messages = await fetchProjectAgentMessages(projectId);
          set((state) => ({
            agentMessagesByProject: {
              ...state.agentMessagesByProject,
              [projectId]: messages,
            },
          }));
          return messages;
        } catch {
          return [];
        }
      },

      runProjectAgent: async (projectId, message) => {
        const existingMessages = get().agentMessagesByProject[projectId] || [];
        const history = existingMessages.slice(-16).map((m) => ({
          role: m.role,
          content: m.content,
        }));
        try {
          const result = await runProjectAgentRemote(projectId, message, history);
          if (result.project) {
            get().upsertProject(result.project);
          }
          set((state) => ({
            agentMessagesByProject: {
              ...state.agentMessagesByProject,
              [projectId]: result.messages || [],
            },
            backendStatus: 'online',
            backendError: '',
          }));
          return result;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      syncProjectsFromBackend: async () => {
        set({ isLoadingProjects: true, backendError: '' });
        try {
          const summaries = await fetchProjects();
          const projects = await Promise.all(
            summaries.map((summary) => fetchProjectById(summary.id))
          );
          const currentId = get().activeProjectId;
          set({
            projects,
            activeProjectId: projects.some((project) => project.id === currentId)
              ? currentId
              : projects[0]?.id || null,
            backendStatus: 'online',
            backendError: '',
            isLoadingProjects: false,
          });
          return projects;
        } catch (error) {
          set({
            backendStatus: error?.response ? 'online' : 'offline',
            backendError: getErrorMessage(error),
            isLoadingProjects: false,
          });
          throw error;
        }
      },

      createEmptyProject: async (name) => {
        try {
          const project = await createEmptyProjectRemote(name);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      discoverInProject: async (projectId, prompt, options = {}) => {
        try {
          const project = await discoverProjectPromptRemote(projectId, prompt, options);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      analyzePrompt: async (payload) => {
        try {
          const project = await analyzePromptRemote(payload);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      answerQuestion: async (projectId, questionId, answer) => {
        try {
          const project = await answerQuestionRemote(projectId, questionId, answer);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      updateRequirement: async (projectId, reqId, patch) => {
        try {
          const project = await updateRequirementRemote(projectId, reqId, patch);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      addRequirement: async (projectId, payload) => {
        try {
          const project = await createRequirementRemote(projectId, payload);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      resolveConflict: async (
        projectId,
        conflictId,
        resolutionChoice,
        keepStatement
      ) => {
        try {
          const project = await resolveConflictRemote(
            projectId,
            conflictId,
            resolutionChoice,
            keepStatement
          );
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      compileBrief: async (projectId, allowOpenGaps = true) => {
        try {
          const project = await compileBriefRemote(projectId, allowOpenGaps);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      updateSectionContent: async (projectId, sectionKey, content) => {
        try {
          const project = await updateSectionRemote(
            projectId,
            sectionKey,
            content
          );
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      updateProjectMeta: async (projectId, patch) => {
        try {
          const project = await updateProjectMetaRemote(projectId, patch);
          get().upsertProject(project);
          return project;
        } catch (error) {
          throwBackendError(error, set);
        }
      },

      deleteProject: async (projectId) => {
        try {
          await deleteProjectRemote(projectId);
          set((state) => {
            const projects = state.projects.filter(
              (project) => project.id !== projectId
            );
            const nextAgentMessages = { ...state.agentMessagesByProject };
            delete nextAgentMessages[projectId];
            return {
              projects,
              agentMessagesByProject: nextAgentMessages,
              activeProjectId:
                state.activeProjectId === projectId
                  ? projects[0]?.id || null
                  : state.activeProjectId,
              backendStatus: 'online',
              backendError: '',
            };
          });
        } catch (error) {
          throwBackendError(error, set);
        }
      },
    }),
    {
      name: 'briefmind-workspace-storage',
      version: 1,
      storage: createJSONStorage(() => localStorage),
      partialize: (state) => ({
        apiBaseUrl: state.apiBaseUrl,
        pagePrefs: state.pagePrefs,
      }),
      migrate: (persistedState) => ({
        apiBaseUrl: persistedState?.apiBaseUrl || getBackendBaseUrl(),
        pagePrefs: persistedState?.pagePrefs || DEFAULT_PAGE_PREFS,
      }),
    }
  )
);
