import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  FileCode2,
  FileJson,
  FilePlus,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  Pencil,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { useWorkbenchStore } from '../store/useWorkbenchStore';
import {
  createGeneratedFolderRemote,
  deleteGeneratedFileRemote,
  fetchBuildChangesRemote,
  renameGeneratedPathRemote,
  writeGeneratedFileRemote,
} from '../services/api';
import ChangesPanel from '../components/workbench/ChangesPanel';

function fileIconColor(name = '') {
  const ext = name.split('.').pop()?.toLowerCase();
  const map = {
    html: 'text-orange-400',
    htm: 'text-orange-400',
    css: 'text-sky-400',
    scss: 'text-pink-400',
    js: 'text-amber-300',
    jsx: 'text-cyan-400',
    ts: 'text-blue-400',
    tsx: 'text-blue-400',
    py: 'text-sky-300',
    json: 'text-yellow-400',
    md: 'text-slate-400',
    sql: 'text-emerald-400',
    sh: 'text-emerald-300',
  };
  return map[ext] || 'text-[var(--bm-text-muted)]';
}

function FileIcon({ name }) {
  const ext = name.split('.').pop()?.toLowerCase();
  const color = fileIconColor(name);
  if (ext === 'json') return <FileJson className={`h-4 w-4 shrink-0 ${color}`} />;
  if (ext === 'md' || ext === 'txt')
    return <FileText className={`h-4 w-4 shrink-0 ${color}`} />;
  return <FileCode2 className={`h-4 w-4 shrink-0 ${color}`} />;
}

function buildTree(paths, folders = []) {
  const root = { name: '', path: '', dirs: {}, files: [] };
  for (const folderPath of folders || []) {
    const parts = folderPath.split('/').filter(Boolean);
    let node = root;
    for (let i = 0; i < parts.length; i += 1) {
      const part = parts[i];
      if (!node.dirs[part]) {
        node.dirs[part] = {
          name: part,
          path: parts.slice(0, i + 1).join('/'),
          dirs: {},
          files: [],
        };
      }
      node = node.dirs[part];
    }
  }
  for (const fullPath of paths || []) {
    const parts = fullPath.split('/').filter(Boolean);
    let node = root;
    for (let i = 0; i < parts.length; i += 1) {
      const part = parts[i];
      if (i === parts.length - 1) {
        node.files.push({ name: part, path: fullPath });
      } else {
        if (!node.dirs[part]) {
          node.dirs[part] = {
            name: part,
            path: parts.slice(0, i + 1).join('/'),
            dirs: {},
            files: [],
          };
        }
        node = node.dirs[part];
      }
    }
  }
  return root;
}

function FileTreeNode({
  node,
  depth = 0,
  activeFilePath,
  selectedFolder,
  changeStatusByPath,
  collapseVersion,
  renamingPath,
  renameDraft,
  onSelectFolder,
  onStartCreateInFolder,
  onStartRename,
  onRenameDraftChange,
  onCommitRename,
  onCancelRename,
  onOpenFile,
  onDeletePath,
}) {
  const [expanded, setExpanded] = useState(true);

  useEffect(() => {
    if (collapseVersion > 0) setExpanded(false);
  }, [collapseVersion]);

  const dirs = Object.values(node.dirs).sort((a, b) => a.name.localeCompare(b.name));
  const files = [...node.files].sort((a, b) => a.name.localeCompare(b.name));
  const isFolderSelected = Boolean(node.path && selectedFolder === node.path);

  return (
    <div>
      {node.name && (
        <div
          onClick={(e) => {
            e.stopPropagation();
            onSelectFolder(node.path);
            setExpanded((v) => !v);
          }}
          style={{ paddingLeft: `${depth * 14 + 10}px` }}
          className={`group mx-1.5 flex h-[28px] cursor-pointer items-center justify-between rounded-[6px] pr-2 text-left text-[13.5px] transition-colors ${
            isFolderSelected
              ? 'bg-[var(--bm-active-row)] text-[var(--bm-text-bright)]'
              : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)]'
          }`}
        >
          <div className="flex min-w-0 items-center gap-1.5">
            {expanded ? (
              <ChevronDown className="h-4 w-4 shrink-0 text-[var(--bm-text-muted)]" />
            ) : (
              <ChevronRight className="h-4 w-4 shrink-0 text-[var(--bm-text-muted)]" />
            )}
            {expanded ? (
              <FolderOpen className="h-4 w-4 shrink-0 text-amber-400/90" />
            ) : (
              <Folder className="h-4 w-4 shrink-0 text-amber-400/80" />
            )}
            <span className="truncate font-medium">{node.name}</span>
          </div>

          <div className="hidden shrink-0 items-center gap-0.5 group-hover:flex">
            <button
              type="button"
              title={`New file inside ${node.name}`}
              onClick={(e) => {
                e.stopPropagation();
                setExpanded(true);
                onStartCreateInFolder('file', node.path);
              }}
              className="rounded p-1 text-[var(--bm-text-muted)] hover:bg-[var(--bm-border)] hover:text-[var(--bm-text-bright)]"
            >
              <FilePlus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              title={`New folder inside ${node.name}`}
              onClick={(e) => {
                e.stopPropagation();
                setExpanded(true);
                onStartCreateInFolder('folder', node.path);
              }}
              className="rounded p-1 text-[var(--bm-text-muted)] hover:bg-[var(--bm-border)] hover:text-[var(--bm-text-bright)]"
            >
              <FolderPlus className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              title={`Delete folder ${node.name}`}
              onClick={(e) => {
                e.stopPropagation();
                onDeletePath(node.path);
              }}
              className="rounded p-1 text-[var(--bm-text-muted)] hover:bg-[var(--bm-border)] hover:text-rose-400"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {expanded && (
        <div>
          {dirs.map((dir) => (
            <FileTreeNode
              key={dir.path}
              node={dir}
              depth={node.name ? depth + 1 : depth}
              activeFilePath={activeFilePath}
              selectedFolder={selectedFolder}
              changeStatusByPath={changeStatusByPath}
              collapseVersion={collapseVersion}
              renamingPath={renamingPath}
              renameDraft={renameDraft}
              onSelectFolder={onSelectFolder}
              onStartCreateInFolder={onStartCreateInFolder}
              onStartRename={onStartRename}
              onRenameDraftChange={onRenameDraftChange}
              onCommitRename={onCommitRename}
              onCancelRename={onCancelRename}
              onOpenFile={onOpenFile}
              onDeletePath={onDeletePath}
            />
          ))}
          {files.map((file) => {
            const isActive = activeFilePath === file.path;
            const isRenaming = renamingPath === file.path;
            const change = changeStatusByPath[file.path];
            const statusChar = change ? change[0].toUpperCase() : null;
            const statusColor =
              change === 'added'
                ? 'text-emerald-400'
                : change === 'deleted'
                  ? 'text-rose-400'
                  : 'text-amber-400';

            if (isRenaming) {
              return (
                <form
                  key={file.path}
                  onSubmit={(e) => {
                    e.preventDefault();
                    onCommitRename(file.path);
                  }}
                  style={{ paddingLeft: `${(node.name ? depth + 1 : depth) * 14 + 14}px` }}
                  className="mx-1.5 flex h-[30px] items-center gap-1.5 pr-2"
                >
                  <FileIcon name={renameDraft || file.name} />
                  <input
                    type="text"
                    autoFocus
                    value={renameDraft}
                    onChange={(e) => onRenameDraftChange(e.target.value)}
                    onBlur={onCancelRename}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape') onCancelRename();
                    }}
                    className="h-[24px] flex-1 rounded-[5px] border border-[var(--bm-accent)] bg-[var(--bm-editor)] px-2 text-[13px] text-[var(--bm-text-bright)] outline-none"
                  />
                </form>
              );
            }

            return (
              <div
                key={file.path}
                onClick={(e) => {
                  e.stopPropagation();
                  const parentDir = file.path.includes('/')
                    ? file.path.slice(0, file.path.lastIndexOf('/'))
                    : '';
                  onSelectFolder(parentDir);
                  onOpenFile(file.path);
                }}
                style={{ paddingLeft: `${(node.name ? depth + 1 : depth) * 14 + 18}px` }}
                className={`group mx-1.5 flex h-[28px] cursor-pointer items-center justify-between rounded-[6px] pr-2 text-[13.5px] transition-colors ${
                  isActive
                    ? 'bg-[var(--bm-active-row)] font-medium text-[var(--bm-text-bright)]'
                    : 'text-[var(--bm-text)] hover:bg-[var(--bm-hover)]'
                }`}
              >
                <div className="flex min-w-0 items-center gap-2">
                  <FileIcon name={file.name} />
                  <span className={`truncate ${change === 'modified' ? 'text-amber-300' : ''}`}>
                    {file.name}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    title="Rename"
                    onClick={(e) => {
                      e.stopPropagation();
                      onStartRename(file.path);
                    }}
                    className="hidden rounded p-1 text-[var(--bm-text-muted)] hover:text-[var(--bm-text-bright)] group-hover:inline-flex"
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    title="Delete"
                    onClick={(e) => {
                      e.stopPropagation();
                      onDeletePath(file.path);
                    }}
                    className="hidden rounded p-1 text-[var(--bm-text-muted)] hover:text-rose-400 group-hover:inline-flex"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                  {statusChar && (
                    <span className={`font-mono text-[11.5px] font-semibold ${statusColor}`}>
                      {statusChar}
                    </span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export default function Sidebar() {
  const projects = useAppStore((s) => s.projects);
  const activeProjectId = useAppStore((s) => s.activeProjectId);

  const wb = useWorkbenchStore();
  const activeProject =
    projects.find((p) => p.id === activeProjectId) || projects[0] || null;
  const activeTab = wb.openTabs.find((t) => t.id === wb.activeTabId);
  const activeFilePath = activeTab?.type === 'file' ? activeTab.filePath : null;

  const [rootExpanded, setRootExpanded] = useState(true);
  const [collapseVersion, setCollapseVersion] = useState(0);
  const [createKind, setCreateKind] = useState(null); // 'file' | 'folder' | null
  const [createBaseDir, setCreateBaseDir] = useState('');
  const [createName, setCreateName] = useState('');
  const [createError, setCreateError] = useState('');
  const [createBusy, setCreateBusy] = useState(false);
  const [renamingPath, setRenamingPath] = useState(null);
  const [renameDraft, setRenameDraft] = useState('');
  const [changeStatusByPath, setChangeStatusByPath] = useState({});
  const [searchQuery, setSearchQuery] = useState('');

  const fileTree = useMemo(
    () => buildTree(wb.buildFiles, wb.buildFolders),
    [wb.buildFiles, wb.buildFolders]
  );

  const loadChangeIndicators = useCallback(async () => {
    if (!wb.activeBuildId) {
      setChangeStatusByPath({});
      return;
    }
    try {
      const res = await fetchBuildChangesRemote(wb.activeBuildId);
      const map = {};
      for (const c of res?.changes || []) {
        map[c.path] = c.status;
      }
      setChangeStatusByPath(map);
    } catch {
      setChangeStatusByPath({});
    }
  }, [wb.activeBuildId]);

  useEffect(() => {
    loadChangeIndicators();
  }, [loadChangeIndicators, wb.buildFiles.length]);

  const handleRefresh = async () => {
    if (!wb.activeBuildId) return;
    await wb.loadBuild(wb.activeBuildId);
    await loadChangeIndicators();
  };

  const startCreate = (kind, baseDir = wb.selectedFolder || '') => {
    setRootExpanded(true);
    setCreateError('');
    setCreateKind(kind);
    setCreateBaseDir(baseDir);
    setCreateName('');
  };

  const handleCreateSubmit = async (e) => {
    e.preventDefault();
    const raw = createName.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    if (!raw || createBusy) return;
    const fullPath = createBaseDir ? `${createBaseDir}/${raw}` : raw;

    setCreateBusy(true);
    setCreateError('');
    try {
      let targetBuildId = wb.activeBuildId;
      if (!targetBuildId) {
        const created = await wb.ensureWorkspaceForProject(
          activeProject?.id || null,
          activeProject?.title || 'Workspace'
        );
        targetBuildId = created?.id;
      }
      if (!targetBuildId) {
        setCreateError('Workspace could not be initialized.');
        return;
      }
      if (createKind === 'folder') {
        await createGeneratedFolderRemote(targetBuildId, fullPath);
        await wb.loadBuild(targetBuildId);
        wb.setSelectedFolder(fullPath);
      } else {
        await writeGeneratedFileRemote(targetBuildId, fullPath, '');
        await wb.loadBuild(targetBuildId);
        await wb.openFile(targetBuildId, fullPath);
      }
      setCreateName('');
      setCreateKind(null);
    } catch (err) {
      setCreateError(err?.response?.data?.detail || err.message || 'Failed to create path.');
    } finally {
      setCreateBusy(false);
    }
  };

  const handleCommitRename = async (oldPath) => {
    const next = renameDraft.trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    setRenamingPath(null);
    if (!next || next === oldPath || !wb.activeBuildId) return;
    await renameGeneratedPathRemote(wb.activeBuildId, oldPath, next);
    await wb.loadBuild(wb.activeBuildId);
    await wb.openFile(wb.activeBuildId, next);
  };

  const handleDeletePath = async (targetPath) => {
    if (!wb.activeBuildId) return;
    if (!window.confirm(`Delete "${targetPath}"?`)) return;
    await deleteGeneratedFileRemote(wb.activeBuildId, targetPath);
    wb.closeEditorTab(`file:${wb.activeBuildId}:${targetPath}`);
    if (wb.selectedFolder === targetPath) {
      wb.setSelectedFolder('');
    }
    await wb.loadBuild(wb.activeBuildId);
  };

  const filteredFiles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    return (wb.buildFiles || []).filter((f) => f.toLowerCase().includes(q));
  }, [wb.buildFiles, searchQuery]);

  return (
    <aside
      style={{ width: `${wb.sidebarWidth}px` }}
      className="flex h-full shrink-0 select-none flex-col border-r border-[var(--bm-border)] bg-[var(--bm-sidebar)] text-[13.5px]"
    >
      {/* EXPLORER VIEW — Antigravity Hierarchical File Tree */}
      {wb.activeSidebar === 'explorer' && (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex h-[40px] shrink-0 items-center justify-between px-3.5 text-[12px] font-semibold uppercase tracking-[0.09em] text-[var(--bm-text-secondary)]">
            <span>Explorer</span>
            {wb.selectedFolder && (
              <button
                type="button"
                onClick={() => wb.setSelectedFolder('')}
                title="Clear selected folder scope"
                className="max-w-[125px] truncate rounded-md bg-[var(--bm-accent-subtle)] px-2 py-0.5 font-mono text-[11px] normal-case tracking-normal text-[var(--bm-accent)]"
              >
                /{wb.selectedFolder} ×
              </button>
            )}
          </div>

          {/* Active Workspace Root Section Header */}
          <div className="group flex h-[32px] shrink-0 items-center justify-between border-y border-[var(--bm-border)] px-2 text-[12.5px] font-semibold uppercase tracking-[0.04em] text-[var(--bm-text-bright)] hover:bg-[var(--bm-hover)]">
            <button
              type="button"
              onClick={() => {
                wb.setSelectedFolder('');
                setRootExpanded((v) => !v);
              }}
              className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
            >
              {rootExpanded ? (
                <ChevronDown className="h-4 w-4 shrink-0 text-[var(--bm-text-secondary)]" />
              ) : (
                <ChevronRight className="h-4 w-4 shrink-0 text-[var(--bm-text-secondary)]" />
              )}
              <span className="truncate">
                {activeProject ? activeProject.title : 'WORKSPACE'}
              </span>
            </button>

            <div className="flex shrink-0 items-center gap-0.5">
              <button
                type="button"
                title={
                  wb.selectedFolder
                    ? `New File in ${wb.selectedFolder}/`
                    : 'New File'
                }
                onClick={() => startCreate('file', wb.selectedFolder || '')}
                className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-border)] hover:text-[var(--bm-text-bright)]"
              >
                <FilePlus className="h-4 w-4" />
              </button>
              <button
                type="button"
                title={
                  wb.selectedFolder
                    ? `New Folder in ${wb.selectedFolder}/`
                    : 'New Folder'
                }
                onClick={() => startCreate('folder', wb.selectedFolder || '')}
                className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-border)] hover:text-[var(--bm-text-bright)]"
              >
                <FolderPlus className="h-4 w-4" />
              </button>
              <button
                type="button"
                title="Refresh Explorer"
                onClick={handleRefresh}
                className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-border)] hover:text-[var(--bm-text-bright)]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                title="Collapse Folders"
                onClick={() => setCollapseVersion((v) => v + 1)}
                className="rounded p-1 text-[var(--bm-text-secondary)] hover:bg-[var(--bm-border)] hover:text-[var(--bm-text-bright)]"
              >
                <ChevronsDownUp className="h-4 w-4" />
              </button>
            </div>
          </div>

          {createKind && (
            <form
              onSubmit={handleCreateSubmit}
              className="space-y-1.5 border-b border-[var(--bm-border)] bg-[var(--bm-panel)] px-2.5 py-2"
            >
              <div className="flex items-center justify-between text-[12px] text-[var(--bm-text-muted)]">
                <span>
                  New {createKind} in{' '}
                  <span className="font-mono text-[var(--bm-accent)]">
                    /{createBaseDir || ''}
                  </span>
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <input
                  type="text"
                  autoFocus
                  disabled={createBusy}
                  value={createName}
                  onChange={(e) => setCreateName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      setCreateKind(null);
                      setCreateError('');
                    }
                  }}
                  placeholder={
                    createKind === 'folder' ? 'components' : 'main.py or index.html'
                  }
                  className="min-w-0 flex-1 rounded-[6px] border border-[var(--bm-accent)] bg-[var(--bm-editor)] px-2.5 py-1 text-[13px] text-[var(--bm-text-bright)] outline-none"
                />
                <button
                  type="submit"
                  disabled={createBusy || !createName.trim()}
                  className="rounded-[6px] bg-[var(--bm-accent)] px-2.5 py-1 text-[12.5px] font-medium text-white hover:opacity-90 disabled:opacity-40"
                >
                  Add
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreateKind(null);
                    setCreateError('');
                  }}
                  className="rounded px-1.5 py-1 text-[13px] text-[var(--bm-text-muted)] hover:bg-[var(--bm-hover)]"
                >
                  ×
                </button>
              </div>
              {createError && (
                <div className="text-[12px] text-rose-400">{createError}</div>
              )}
            </form>
          )}

          {rootExpanded && (
            <div
              onClick={() => wb.setSelectedFolder('')}
              className="min-h-0 flex-1 overflow-y-auto py-1.5"
            >
              {wb.buildFiles.length === 0 && (wb.buildFolders?.length || 0) === 0 ? (
                <div className="px-4 py-4 text-[13px] leading-relaxed text-[var(--bm-text-muted)]">
                  No files yet. Click the icons above to add files or describe what you want to
                  build in the Agent panel.
                </div>
              ) : (
                <FileTreeNode
                  node={fileTree}
                  activeFilePath={activeFilePath}
                  selectedFolder={wb.selectedFolder}
                  changeStatusByPath={changeStatusByPath}
                  collapseVersion={collapseVersion}
                  renamingPath={renamingPath}
                  renameDraft={renameDraft}
                  onSelectFolder={(dir) => wb.setSelectedFolder(dir)}
                  onStartCreateInFolder={(kind, dir) => startCreate(kind, dir)}
                  onStartRename={(p) => {
                    setRenamingPath(p);
                    setRenameDraft(p);
                  }}
                  onRenameDraftChange={setRenameDraft}
                  onCommitRename={handleCommitRename}
                  onCancelRename={() => setRenamingPath(null)}
                  onOpenFile={(filePath) => wb.openFile(wb.activeBuildId, filePath)}
                  onDeletePath={handleDeletePath}
                />
              )}
            </div>
          )}
        </div>
      )}

      {/* SEARCH VIEW */}
      {wb.activeSidebar === 'search' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex h-[40px] shrink-0 items-center px-3.5 text-[12px] font-semibold uppercase tracking-[0.09em] text-[var(--bm-text-secondary)]">
            Search
          </div>
          <div className="border-y border-[var(--bm-border)] p-2.5">
            <div className="flex items-center gap-2 rounded-[8px] border border-[var(--bm-border-strong)] bg-[var(--bm-editor)] px-2.5 py-1.5 focus-within:border-[var(--bm-accent)]">
              <Search className="h-4 w-4 text-[var(--bm-text-muted)]" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search workspace files..."
                className="w-full bg-transparent text-[13.5px] text-[var(--bm-text-bright)] outline-none placeholder:text-[var(--bm-text-muted)]"
              />
            </div>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
            {searchQuery.trim() && filteredFiles.length === 0 ? (
              <div className="px-3 py-3 text-[13px] text-[var(--bm-text-muted)]">
                No matching files found.
              </div>
            ) : (
              filteredFiles.map((filePath) => (
                <button
                  key={filePath}
                  type="button"
                  onClick={() => wb.activeBuildId && wb.openFile(wb.activeBuildId, filePath)}
                  className="flex w-full items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-left text-[13.5px] text-[var(--bm-text)] hover:bg-[var(--bm-hover)] hover:text-[var(--bm-text-bright)]"
                >
                  <FileIcon name={filePath} />
                  <span className="truncate">{filePath}</span>
                </button>
              ))
            )}
          </div>
        </div>
      )}

      {/* CHANGES VIEW */}
      {wb.activeSidebar === 'changes' && (
        <ChangesPanel
          buildId={wb.activeBuildId}
          onAfterRevert={() => wb.activeBuildId && wb.loadBuild(wb.activeBuildId)}
          onOpenDiff={(filePath, diffText, status) =>
            wb.openDiff(wb.activeBuildId, filePath, diffText, status)
          }
        />
      )}
    </aside>
  );
}
