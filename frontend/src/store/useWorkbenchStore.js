import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';
import { useAppStore } from './useAppStore';
import {
  fetchAgentBuildById,
  fetchAgentBuilds,
  fetchBuildProcessStatusRemote,
  initAgentBuildWorkspaceRemote,
  readGeneratedFileRemote,
  writeGeneratedFileRemote,
} from '../services/api';

const WELCOME_TAB = {
  id: 'welcome',
  type: 'welcome',
  title: 'Welcome',
};

export const useWorkbenchStore = create(
  persist(
    (set, get) => ({
      // Layout & UI state (non-sensitive persisted)
      theme: 'dark',
      activeSidebar: 'explorer', // 'explorer' | 'search' | 'changes' | 'requirements' | 'agents'
      explorerVisible: true,
      agentPanelVisible: true,
      terminalVisible: false,
      uiMode: 'developer', // 'developer' | 'product'
      sidebarWidth: 280,
      agentPanelWidth: 430,
      terminalHeight: 245,
      editorFontSize: 14,
      agentMode: 'planning', // 'planning' | 'fast'
      selectedModel: 'auto', // 'auto' | verified model id
      activeBottomTab: 'terminal', // 'terminal' | 'output' | 'problems' | 'mcp'
      splitPreviewOpen: false,
      developerMode: false,

      // Overlays (non-persisted)
      commandPaletteOpen: false,
      authModalOpen: false,
      newProjectModalOpen: false,
      settingsModalOpen: false,
      manageTerminalsOpen: false,

      // Multi-tab editor state
      openTabs: [WELCOME_TAB],
      activeTabId: 'welcome',

      // Build workspace & Monaco unsaved buffers (project-isolated)
      builds: [],
      activeBuildId: null,
      buildFiles: [],
      buildFolders: [],
      selectedFolder: '',
      buildMessages: [],
      unsavedBuffers: {}, // { `${buildId}::${path}`: { original, draft } }
      runtimeStatus: null,
      pipelineJob: null,
      pipelineEvents: [],
      pipelineRunning: false,
      terminalSessionNonce: 0,
      pendingTerminalCommand: null,

      // Appearance & Layout Commands
      setTheme: (theme) => set({ theme }),
      toggleTheme: () =>
        set((s) => ({ theme: s.theme === 'dark' ? 'light' : 'dark' })),
      setEditorFontSize: (size) =>
        set({ editorFontSize: Math.max(12, Math.min(20, Number(size) || 14)) }),
      setAgentMode: (agentMode) => set({ agentMode }),
      setSelectedModel: (selectedModel) => set({ selectedModel: selectedModel || 'auto' }),
      setSidebarWidth: (w) => set({ sidebarWidth: Math.max(220, Math.min(480, w)) }),
      setAgentPanelWidth: (w) =>
        set({ agentPanelWidth: Math.max(340, Math.min(640, w)) }),
      setTerminalHeight: (h) =>
        set({ terminalHeight: Math.max(150, Math.min(540, h)) }),
      setActiveBottomTab: (tab) => set({ activeBottomTab: tab, terminalVisible: true }),
      toggleExplorer: () => set((s) => ({ explorerVisible: !s.explorerVisible })),
      toggleAgentPanel: () => set((s) => ({ agentPanelVisible: !s.agentPanelVisible })),
      toggleTerminal: () => set((s) => ({ terminalVisible: !s.terminalVisible })),
      toggleSplitPreview: () => set((s) => ({ splitPreviewOpen: !s.splitPreviewOpen })),
      toggleDeveloperMode: () => set((s) => ({ developerMode: !s.developerMode })),
      setUiMode: (uiMode) => set({ uiMode: uiMode === 'product' ? 'product' : 'developer' }),
      toggleUiMode: () =>
        set((s) => ({ uiMode: s.uiMode === 'product' ? 'developer' : 'product' })),
      setCommandPaletteOpen: (open) => set({ commandPaletteOpen: open }),
      setAuthModalOpen: (open) => set({ authModalOpen: open }),
      setNewProjectModalOpen: (open) => set({ newProjectModalOpen: open }),
      setSettingsModalOpen: (open) => set({ settingsModalOpen: open }),
      setManageTerminalsOpen: (open) => set({ manageTerminalsOpen: open }),
      resetUserWorkspace: () =>
        set({
          openTabs: [WELCOME_TAB],
          activeTabId: 'welcome',
          builds: [],
          activeBuildId: null,
          buildFiles: [],
          buildFolders: [],
          selectedFolder: '',
          buildMessages: [],
          unsavedBuffers: {},
          runtimeStatus: null,
          pipelineJob: null,
          pipelineEvents: [],
          pipelineRunning: false,
          pendingTerminalCommand: null,
        }),

      openSidebar: (panel) =>
        set((s) => ({
          activeSidebar: panel,
          explorerVisible:
            s.activeSidebar === panel && s.explorerVisible ? false : true,
        })),

      // Editor Tab Commands
      openEditorTab: (tab) =>
        set((s) => {
          const exists = s.openTabs.some((t) => t.id === tab.id);
          return {
            openTabs: exists
              ? s.openTabs.map((t) => (t.id === tab.id ? { ...t, ...tab } : t))
              : [...s.openTabs, tab],
            activeTabId: tab.id,
          };
        }),

      activateEditorTab: (tabId) => set({ activeTabId: tabId }),

      closeEditorTab: (tabId) =>
        set((s) => {
          const remaining = s.openTabs.filter((t) => t.id !== tabId);
          const nextTabs = remaining.length > 0 ? remaining : [WELCOME_TAB];
          const nextActive =
            s.activeTabId === tabId
              ? nextTabs[nextTabs.length - 1].id
              : s.activeTabId;
          return { openTabs: nextTabs, activeTabId: nextActive };
        }),

      openRequirements: (projectId, projectTitle = 'Requirements') =>
        get().openEditorTab({
          id: `requirements:${projectId || 'active'}`,
          type: 'requirements',
          title: `Requirements · ${projectTitle}`,
          projectId,
        }),

      openBrief: (projectId, projectTitle = 'Brief') =>
        get().openEditorTab({
          id: `brief:${projectId || 'active'}`,
          type: 'brief',
          title: `Brief · ${projectTitle}`,
          projectId,
        }),

      openPreview: (buildId, options = {}) => {
        const targetBuild = buildId || get().activeBuildId || 'active';
        if (options?.createNew) {
          const existingPreviews = get().openTabs.filter((t) => t.type === 'preview');
          const nextNum = existingPreviews.length + 1;
          const uniqueId = `preview:${targetBuild}:${Date.now().toString(36)}-${nextNum}`;
          return get().openEditorTab({
            id: uniqueId,
            type: 'preview',
            title: options.title || `Browser Preview ${nextNum}`,
            buildId: buildId || get().activeBuildId,
            initialUrl: options.initialUrl || '',
          });
        }
        return get().openEditorTab({
          id: `preview:${targetBuild}`,
          type: 'preview',
          title: options?.title || 'Browser Preview',
          buildId: buildId || get().activeBuildId,
          initialUrl: options?.initialUrl || '',
        });
      },

      openAgentManager: () =>
        get().openEditorTab({
          id: 'agents',
          type: 'agents',
          title: 'Agent Manager',
        }),

      openEvaluation: () =>
        get().openEditorTab({
          id: 'evaluation',
          type: 'evaluation',
          title: 'Evaluation',
        }),

      openVerificationReport: (projectId, projectTitle = 'Project') =>
        get().openEditorTab({
          id: `verification:${projectId || 'active'}`,
          type: 'verification',
          title: `Verification · ${projectTitle}`,
          projectId,
        }),

      openSettings: () => set({ settingsModalOpen: true }),

      openArtifact: (artifact) =>
        get().openEditorTab({
          id: `artifact:${artifact.id}`,
          type: 'artifact',
          title: artifact.title || 'Artifact',
          artifact,
        }),

      openDiff: (buildId, filePath, diffText, status) =>
        get().openEditorTab({
          id: `diff:${buildId}:${filePath}`,
          type: 'diff',
          title: `Diff · ${filePath.split('/').pop()}`,
          buildId,
          filePath,
          diffText,
          changeStatus: status,
        }),

      // Workspace & File Commands
      refreshBuilds: async () => {
        try {
          const builds = await fetchAgentBuilds();
          set({ builds });
          return builds;
        } catch {
          return [];
        }
      },

      setSelectedFolder: (folder) => set({ selectedFolder: folder || '' }),
      runTerminalCommand: (command) =>
        set({
          terminalVisible: true,
          activeBottomTab: 'terminal',
          pendingTerminalCommand: { command, nonce: Date.now() },
        }),
      clearPendingTerminalCommand: () => set({ pendingTerminalCommand: null }),

      ensureWorkspaceForProject: async (projectId, projectTitle = null) => {
        // Immediately isolate state so previous project's buildId/files never leak
        const current = get().builds.find((b) => b.id === get().activeBuildId);
        if (projectId && current && current.linked_project_id !== projectId) {
          set({
            activeBuildId: null,
            buildFiles: [],
            buildFolders: [],
            buildMessages: [],
            selectedFolder: '',
            runtimeStatus: null,
          });
        }
        const list = await get().refreshBuilds();
        const match = projectId
          ? list.find((b) => b.linked_project_id === projectId)
          : list[0];
        if (match) {
          return get().loadBuild(match.id, projectId);
        }
        const created = await initAgentBuildWorkspaceRemote({
          linkedProjectId: projectId || null,
          title: projectTitle ? `${projectTitle} — Workspace` : null,
        });
        if (
          projectId &&
          useAppStore.getState().activeProjectId !== projectId
        ) {
          await get().refreshBuilds();
          return created;
        }
        set({
          activeBuildId: created.id,
          buildFiles: created.files || [],
          buildFolders: created.folders || [],
          buildMessages: created.messages || [],
          selectedFolder: '',
          runtimeStatus: null,
        });
        await get().refreshBuilds();
        return created;
      },

      loadBuild: async (buildId, expectedProjectId = null) => {
        const [record, runtime] = await Promise.all([
          fetchAgentBuildById(buildId),
          fetchBuildProcessStatusRemote(buildId).catch(() => null),
        ]);
        if (
          expectedProjectId &&
          useAppStore.getState().activeProjectId !== expectedProjectId
        ) {
          return record;
        }
        set({
          activeBuildId: record.id,
          buildFiles: record.files || [],
          buildFolders: record.folders || [],
          buildMessages: record.messages || [],
          runtimeStatus: runtime,
        });
        return record;
      },

      openFile: async (buildId, filePath) => {
        if (!buildId || !filePath) return;
        const key = `${buildId}::${filePath}`;
        const existingBuffer = get().unsavedBuffers[key];
        get().openEditorTab({
          id: `file:${buildId}:${filePath}`,
          type: 'file',
          title: filePath.split('/').pop(),
          buildId,
          filePath,
        });
        if (!existingBuffer) {
          const res = await readGeneratedFileRemote(buildId, filePath);
          const content = res.content || '';
          set((s) => ({
            unsavedBuffers: {
              ...s.unsavedBuffers,
              [key]: { original: content, draft: content },
            },
          }));
        }
      },

      updateFileDraft: (buildId, filePath, draft) =>
        set((s) => {
          const key = `${buildId}::${filePath}`;
          const prev = s.unsavedBuffers[key] || { original: '', draft: '' };
          return {
            unsavedBuffers: {
              ...s.unsavedBuffers,
              [key]: { ...prev, draft },
            },
          };
        }),

      saveFile: async (buildId, filePath) => {
        const key = `${buildId}::${filePath}`;
        const buf = get().unsavedBuffers[key];
        if (!buf) return;
        const res = await writeGeneratedFileRemote(buildId, filePath, buf.draft);
        set((s) => ({
          buildFiles: Array.isArray(res.files) ? res.files : s.buildFiles,
          unsavedBuffers: {
            ...s.unsavedBuffers,
            [key]: { original: buf.draft, draft: buf.draft },
          },
        }));
      },

      saveAllFiles: async () => {
        const entries = Object.entries(get().unsavedBuffers);
        for (const [key, buf] of entries) {
          if (buf.draft !== buf.original) {
            const [bId, fPath] = key.split('::');
            await get().saveFile(bId, fPath);
          }
        }
      },

      setRuntimeStatus: (runtimeStatus) => set({ runtimeStatus }),
      setPipelineState: (patch) => set(patch),
      bumpTerminalSession: () =>
        set((s) => ({ terminalSessionNonce: s.terminalSessionNonce + 1 })),
    }),
    {
      name: 'briefmind-ide-layout-v1',
      version: 3,
      storage: createJSONStorage(() => localStorage),
      migrate: (persistedState, version) => {
        if (!persistedState) return persistedState;
        const base = {
          ...persistedState,
          sidebarWidth: Math.max(280, persistedState?.sidebarWidth || 280),
          agentPanelWidth: Math.max(430, persistedState?.agentPanelWidth || 430),
          terminalHeight: Math.max(245, persistedState?.terminalHeight || 245),
          editorFontSize: persistedState?.editorFontSize || 14,
          agentMode: persistedState?.agentMode || 'planning',
          uiMode: persistedState?.uiMode || 'developer',
        };
        if (version < 3) {
          // Enforce lazy terminal allocation on upgrade so opening welcome/empty projects never spawns E2B VMs.
          base.terminalVisible = false;
        }
        return base;
      },
      partialize: (s) => ({
        theme: s.theme,
        uiMode: s.uiMode,
        activeSidebar: s.activeSidebar,
        explorerVisible: s.explorerVisible,
        agentPanelVisible: s.agentPanelVisible,
        sidebarWidth: s.sidebarWidth,
        agentPanelWidth: s.agentPanelWidth,
        terminalHeight: s.terminalHeight,
        editorFontSize: s.editorFontSize,
        agentMode: s.agentMode,
        selectedModel: s.selectedModel,
        developerMode: s.developerMode,
      }),
    }
  )
);
