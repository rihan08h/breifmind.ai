import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Plus,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  ArrowUp,
  Check,
  AlertTriangle,
  Loader2,
  Download,
  FileText,
  Sparkles,
  ExternalLink,
  Bot,
  Code2,
  Wand2,
} from 'lucide-react';
import { useAppStore } from '../store/useAppStore';
import { getPdfExportUrl } from '../services/api';
import AgentToolTrace from '../components/AgentToolTrace';

const REQ_DOT = {
  CONFIRMED: 'bg-emerald-500',
  MISSING: 'bg-amber-400',
  CONFLICT: 'bg-rose-500',
  UNVERIFIED: 'bg-[#8B7CF6]',
};

const REQ_LABEL = {
  CONFIRMED: 'Confirmed',
  MISSING: 'Missing',
  CONFLICT: 'Conflict',
  UNVERIFIED: 'Needs review',
};

export default function WorkspacePage() {
  const navigate = useNavigate();
  const {
    projects,
    activeProjectId,
    setActiveProjectId,
    agentMessagesByProject,
    suggestedActionsByProject,
    loadProjectAgentMessages,
    loadSuggestedActions,
    runProjectAgent,
    analyzePrompt,
    answerQuestion,
    updateRequirement,
    resolveConflict,
    compileBrief,
    capabilities,
    backendError,
    backendStatus,
    isLoadingProjects,
  } = useAppStore();

  const [historyOpen, setHistoryOpen] = useState(true);
  const [artifactOpen, setArtifactOpen] = useState(true);
  const [artifactTab, setArtifactTab] = useState('requirements'); // 'requirements' | 'brief'
  const [isNewChat, setIsNewChat] = useState(false);
  const [inputText, setInputText] = useState('');
  const [replyMode, setReplyMode] = useState('auto'); // 'auto' | 'qa' | 'agent'
  const [isWorking, setIsWorking] = useState(false);
  const [requestError, setRequestError] = useState('');
  const threadEndRef = useRef(null);

  const activeProject = useMemo(
    () => projects.find((p) => p.id === activeProjectId) || null,
    [projects, activeProjectId]
  );

  const currentQuestion = useMemo(() => {
    if (!activeProject) return null;
    return activeProject.questions.find((q) => !q.answered) || null;
  }, [activeProject]);

  const unresolvedConflicts = useMemo(() => {
    if (!activeProject) return [];
    return activeProject.conflicts.filter((c) => !c.resolved);
  }, [activeProject]);

  const briefSections = useMemo(() => {
    return activeProject?.sections || [];
  }, [activeProject]);

  const agentMessages = useMemo(() => {
    if (!activeProject) return [];
    return agentMessagesByProject[activeProject.id] || [];
  }, [activeProject, agentMessagesByProject]);

  const suggestedActions = useMemo(() => {
    if (!activeProject) return [];
    return suggestedActionsByProject[activeProject.id] || [];
  }, [activeProject, suggestedActionsByProject]);

  const showLanding = isNewChat || !activeProject;
  const effectiveReplyMode =
    replyMode === 'agent' || !currentQuestion ? 'agent' : 'qa';

  useEffect(() => {
    if (activeProject?.id && !isNewChat) {
      loadProjectAgentMessages(activeProject.id);
      loadSuggestedActions(activeProject.id);
    }
  }, [
    activeProject?.id,
    activeProject?.updated_at,
    isNewChat,
    loadProjectAgentMessages,
    loadSuggestedActions,
  ]);

  useEffect(() => {
    if (!showLanding) {
      threadEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [agentMessages.length, activeProject?.questions.length, showLanding]);

  const handleStartIdea = async (overridePrompt, domainHint) => {
    const text = (overridePrompt ?? inputText).trim();
    if (!text || isWorking) return;
    setIsWorking(true);
    setRequestError('');
    try {
      await analyzePrompt({ prompt: text, domainHint });
      setInputText('');
      setIsNewChat(false);
      setReplyMode('auto');
      setArtifactOpen(true);
      setArtifactTab('requirements');
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setIsWorking(false);
    }
  };

  const handleAnswer = async (answerText) => {
    const text = (answerText ?? inputText).trim();
    if (!text || !activeProject || !currentQuestion || isWorking) return;
    setIsWorking(true);
    setRequestError('');
    try {
      const updated = await answerQuestion(activeProject.id, currentQuestion.id, text);
      if (!answerText) setInputText('');
      // When all prerequisite questions are answered and no conflicts remain,
      // automatically launch Code Studio and start building the application.
      const remainingQuestions = (updated?.questions || []).filter((q) => !q.answered);
      const openConflicts = (updated?.conflicts || []).filter((c) => !c.resolved);
      if (remainingQuestions.length === 0 && openConflicts.length === 0 && updated?.id) {
        navigate(`/build?fromProject=${encodeURIComponent(updated.id)}&autoBuild=1`);
      }
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setIsWorking(false);
    }
  };

  const handleRunAgent = async (overridePrompt) => {
    const text = (overridePrompt ?? inputText).trim();
    if (!text || !activeProject || isWorking) return;
    setIsWorking(true);
    setRequestError('');
    try {
      await runProjectAgent(activeProject.id, text);
      if (!overridePrompt) setInputText('');
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setIsWorking(false);
    }
  };

  const handleSubmitReply = () => {
    if (effectiveReplyMode === 'qa' && currentQuestion) {
      handleAnswer();
    } else {
      handleRunAgent();
    }
  };

  const handleCompile = async () => {
    if (!activeProject || isWorking) return;
    setIsWorking(true);
    setRequestError('');
    try {
      await compileBrief(activeProject.id, true);
      setArtifactTab('brief');
    } catch (error) {
      setRequestError(error?.response?.data?.detail || error.message);
    } finally {
      setIsWorking(false);
    }
  };

  const handleExportPdf = () => {
    if (!activeProject) return;
    window.open(getPdfExportUrl(activeProject.id), '_blank');
  };

  return (
    <div className="flex h-full w-full overflow-hidden bg-[#F8F9FC]">
      {/* Left Collapsible Conversations List */}
      <AnimatePresence initial={false}>
        {historyOpen && (
          <motion.aside
            initial={{ width: 0, opacity: 0 }}
            animate={{ width: 248, opacity: 1 }}
            exit={{ width: 0, opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="flex h-full shrink-0 flex-col border-r border-[#E7EAF2] bg-white overflow-hidden"
          >
            <div className="flex items-center justify-between px-4 py-3.5">
              <span className="text-sm font-semibold tracking-tight text-[#172033]">
                BriefMind
              </span>
              <button
                type="button"
                onClick={() => setHistoryOpen(false)}
                className="rounded-md p-1 text-[#8C96AA] hover:bg-[#F3F5FA] hover:text-[#172033]"
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            </div>

            <div className="px-3 pb-3">
              <button
                type="button"
                onClick={() => {
                  setIsNewChat(true);
                  setInputText('');
                  setReplyMode('auto');
                }}
                className="flex w-full items-center gap-2 rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] px-3 py-2 text-xs font-medium text-[#172033] transition-colors hover:border-[#405CF5]/40 hover:bg-white"
              >
                <Plus className="h-3.5 w-3.5 text-[#405CF5]" />
                <span>New project brief</span>
              </button>
            </div>

            <div className="px-4 pb-1.5 text-[11px] font-medium text-[#8C96AA]">
              Recent
            </div>
            <div className="flex-1 space-y-0.5 overflow-y-auto px-2.5 pb-4">
              {projects.length === 0 && (
                <p className="px-2.5 py-2 text-xs text-[#8C96AA]">
                  {isLoadingProjects ? 'Loading briefs...' : 'No saved briefs yet.'}
                </p>
              )}
              {projects.map((proj) => {
                const active = !showLanding && proj.id === activeProject?.id;
                return (
                  <button
                    key={proj.id}
                    type="button"
                    onClick={() => {
                      setActiveProjectId(proj.id);
                      setIsNewChat(false);
                      setReplyMode('auto');
                    }}
                    className={`w-full truncate rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors ${
                      active
                        ? 'bg-[#F3F5FA] font-medium text-[#172033]'
                        : 'text-[#4D5871] hover:bg-[#F8F9FC] hover:text-[#172033]'
                    }`}
                  >
                    {proj.title}
                  </button>
                );
              })}
            </div>
          </motion.aside>
        )}
      </AnimatePresence>

      {/* Center Conversational Discovery & Agent Co-Pilot Stream */}
      <div className="flex flex-1 flex-col overflow-hidden">
        <header className="flex h-12 shrink-0 items-center justify-between px-5">
          <div className="flex items-center gap-2">
            {!historyOpen && (
              <button
                type="button"
                onClick={() => setHistoryOpen(true)}
                className="rounded-md p-1.5 text-[#647087] hover:bg-white"
              >
                <PanelLeftOpen className="h-4 w-4" />
              </button>
            )}
            {!showLanding && (
              <span className="truncate text-sm font-medium text-[#172033]">
                {activeProject.title}
              </span>
            )}
          </div>

          {!showLanding && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => navigate(`/build?fromProject=${activeProject.id}`)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#405CF5]/10 px-2.5 py-1 text-xs font-semibold text-[#405CF5] hover:bg-[#405CF5]/15"
              >
                <Code2 className="h-3.5 w-3.5" />
                <span>Build App</span>
              </button>
              <button
                type="button"
                onClick={() => setArtifactOpen((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#E7EAF2] bg-white px-2.5 py-1 text-xs font-medium text-[#4D5871] hover:text-[#172033]"
              >
                {artifactOpen ? (
                  <PanelRightClose className="h-3.5 w-3.5" />
                ) : (
                  <PanelRightOpen className="h-3.5 w-3.5" />
                )}
                <span>Brief &amp; Specs</span>
              </button>
            </div>
          )}
        </header>

        {showLanding ? (
          <div className="flex flex-1 flex-col items-center justify-center px-6 pb-16">
            <motion.div
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              className="w-full max-w-[660px]"
            >
              <div className="mb-6 text-center">
                <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-2xl bg-[#405CF5]/10 text-[#405CF5]">
                  <Sparkles className="h-5 w-5" />
                </div>
                <h1 className="text-[28px] font-semibold tracking-tight text-[#172033]">
                  What are we building today?
                </h1>
                <p className="mt-1.5 text-sm text-[#647087]">
                  Describe your idea in plain English. I&apos;ll extract requirements,
                  spot missing details, and hand off directly to our Agentic Code Builder.
                </p>
                {backendStatus === 'offline' && (
                  <p role="alert" className="mt-3 text-xs text-rose-700">
                    Backend unavailable: {backendError}
                  </p>
                )}
              </div>

              <div className="rounded-2xl border border-[#E7EAF2] bg-white p-4 shadow-[0_4px_24px_rgba(23,32,51,0.04)]">
                <textarea
                  rows={3}
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      handleStartIdea();
                    }
                  }}
                  placeholder="Describe your app, target users, and main workflows..."
                  className="w-full resize-none bg-transparent text-[15px] leading-relaxed text-[#172033] placeholder-[#8C96AA] focus:outline-none"
                />
                <div className="mt-2 flex items-center justify-between pt-2">
                  <span className="text-xs text-[#8C96AA]">
                    {capabilities
                      ? `${capabilities.brief_sections?.length || 12}-section brief · ${
                          capabilities.ai?.active_model || capabilities.ai?.primary_model || 'AI'
                        }${
                          capabilities.orchestration?.framework
                            ? ` · ${capabilities.orchestration.framework}`
                            : ''
                        }${
                          capabilities.mcp_servers?.length
                            ? ` · ${capabilities.mcp_servers.length} MCP servers`
                            : ''
                        }`
                      : 'Connecting to BriefMind backend...'}
                  </span>
                  <button
                    type="button"
                    disabled={!inputText.trim() || isWorking}
                    onClick={() => handleStartIdea()}
                    className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#405CF5] text-white transition-opacity hover:bg-[#344EDB] disabled:opacity-35"
                  >
                    {isWorking ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <ArrowUp className="h-4 w-4" />
                    )}
                  </button>
                </div>
              </div>

              {requestError && (
                <p role="alert" className="mt-3 text-center text-xs text-rose-700">
                  {requestError}
                </p>
              )}
              {isLoadingProjects && (
                <p className="mt-4 flex items-center justify-center gap-2 text-xs text-[#8C96AA]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Loading saved briefs...
                </p>
              )}
            </motion.div>
          </div>
        ) : (
          <>
            <div className="flex-1 overflow-y-auto px-6 py-4">
              <div className="mx-auto max-w-[680px] space-y-6 pb-8">
                {/* Initial User Prompt */}
                <div className="flex justify-end">
                  <div className="max-w-[85%] rounded-2xl bg-[#EEF1FA] px-4 py-3 text-[14.5px] leading-relaxed text-[#172033]">
                    {activeProject.original_prompt}
                  </div>
                </div>

                {/* Assistant Extraction Summary */}
                {activeProject.discovery_summary && (
                  <div className="space-y-2 text-[14.5px] leading-relaxed text-[#172033]">
                    <p>{activeProject.discovery_summary}</p>
                  </div>
                )}

                {requestError && (
                  <p role="alert" className="rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700">
                    {requestError}
                  </p>
                )}

                {/* Completed Q&A Turns */}
                {activeProject.questions
                  .filter((q) => q.answered)
                  .map((q) => (
                    <div key={q.id} className="space-y-4">
                      <div className="text-[14.5px] leading-relaxed text-[#172033]">
                        {q.prompt}
                      </div>
                      <div className="flex justify-end">
                        <div className="max-w-[85%] rounded-2xl bg-[#EEF1FA] px-4 py-2.5 text-[14px] text-[#172033]">
                          {q.selected_option}
                        </div>
                      </div>
                    </div>
                  ))}

                {/* Inline Conflict Alert */}
                {unresolvedConflicts.map((c) => (
                  <div
                    key={c.id}
                    className="rounded-2xl border border-rose-200 bg-rose-50/70 p-4 text-sm"
                  >
                    <div className="flex items-center gap-2 font-semibold text-rose-700">
                      <AlertTriangle className="h-4 w-4" />
                      <span>These two rules conflict</span>
                    </div>
                    <p className="mt-1 text-xs text-rose-900/80">
                      {c.description}
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          resolveConflict(
                            activeProject.id,
                            c.id,
                            c.node_a_statement,
                            c.node_a_statement
                          ).catch((error) =>
                            setRequestError(error?.response?.data?.detail || error.message)
                          )
                        }
                        className="rounded-xl border border-rose-200 bg-white px-3 py-2 text-xs font-medium text-[#172033] hover:border-[#405CF5]"
                      >
                        Keep: {c.node_a_statement}
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          resolveConflict(
                            activeProject.id,
                            c.id,
                            c.node_b_statement,
                            c.node_b_statement
                          ).catch((error) =>
                            setRequestError(error?.response?.data?.detail || error.message)
                          )
                        }
                        className="rounded-xl border border-rose-200 bg-white px-3 py-2 text-xs font-medium text-[#172033] hover:border-[#405CF5]"
                      >
                        Switch to: {c.node_b_statement}
                      </button>
                    </div>
                  </div>
                ))}

                {/* Active Single Question */}
                {currentQuestion ? (
                  <motion.div
                    key={currentQuestion.id}
                    initial={{ opacity: 0, y: 6 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="space-y-3"
                  >
                    <p className="text-[15px] font-medium leading-relaxed text-[#172033]">
                      {currentQuestion.prompt}
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {currentQuestion.options.map((opt) => (
                        <button
                          key={opt}
                          type="button"
                          disabled={isWorking}
                          onClick={() => handleAnswer(opt)}
                          className="rounded-xl border border-[#E7EAF2] bg-white px-3.5 py-2 text-xs font-medium text-[#172033] shadow-2xs transition-all hover:border-[#405CF5] hover:text-[#405CF5]"
                        >
                          {opt}
                        </button>
                      ))}
                    </div>
                  </motion.div>
                ) : (
                  <div className="rounded-2xl border border-[#E7EAF2] bg-white p-4 text-sm text-[#4D5871]">
                    <p className="font-medium text-[#172033]">
                      Discovery questions complete.
                    </p>
                    <p className="mt-1 text-xs text-[#647087]">
                      Review specs, collaborate with the BriefMind Agent Co-Pilot below, compile your
                      12-section dev brief, or launch the Agentic Code Builder directly.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={isWorking}
                        onClick={handleCompile}
                        className="rounded-xl bg-[#405CF5] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#344EDB] disabled:opacity-50"
                      >
                        Compile 12-Section Brief
                      </button>
                      <button
                        type="button"
                        onClick={() => navigate(`/build?fromProject=${activeProject.id}`)}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-[#8B7CF6] px-3.5 py-2 text-xs font-semibold text-white hover:opacity-95"
                      >
                        <Code2 className="h-3.5 w-3.5" />
                        Build App with Agent
                      </button>
                      <button
                        type="button"
                        onClick={() => navigate(`/brief/${activeProject.id}`)}
                        className="rounded-xl border border-[#E7EAF2] px-3.5 py-2 text-xs font-medium text-[#172033] hover:bg-[#F8F9FC]"
                      >
                        Open Full Document
                      </button>
                    </div>
                  </div>
                )}

                {/* Agent Co-Pilot Conversation History */}
                {agentMessages.length > 0 && (
                  <div className="space-y-4 border-t border-[#E7EAF2] pt-5">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-[#405CF5] uppercase">
                      <Bot className="h-3.5 w-3.5" />
                      <span>BriefMind Agent Co-Pilot</span>
                    </div>
                    {agentMessages.map((item, idx) => (
                      <div
                        key={`${item.role}-${idx}-${item.created_at || idx}`}
                        className={`flex ${item.role === 'user' ? 'justify-end' : 'justify-start'}`}
                      >
                        {item.role === 'user' ? (
                          <div className="max-w-[85%] rounded-2xl bg-[#EEF1FA] px-4 py-2.5 text-[14px] text-[#172033]">
                            {item.content}
                          </div>
                        ) : (
                          <div className="w-full rounded-2xl border border-[#E7EAF2] bg-white px-4 py-3.5 shadow-[0_2px_10px_rgba(23,32,51,0.03)]">
                            <AgentToolTrace
                              toolTrace={item.tool_trace}
                              modelUsed={item.model_used}
                            />
                            <div className="markdown-body text-sm">
                              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                                {item.content}
                              </ReactMarkdown>
                            </div>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}

                {isWorking && (
                  <div className="flex items-center gap-2 text-xs text-[#647087]">
                    <Loader2 className="h-4 w-4 animate-spin text-[#405CF5]" />
                    <span>BriefMind Agent is analyzing &amp; executing MCP tools...</span>
                  </div>
                )}

                <div ref={threadEndRef} />
              </div>
            </div>

            {/* Bottom Reply & Agent Co-Pilot Bar */}
            <div className="px-6 pb-4">
              <div className="mx-auto max-w-[680px] space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {currentQuestion && (
                      <div className="inline-flex rounded-lg border border-[#E7EAF2] bg-white p-0.5 text-[11px]">
                        <button
                          type="button"
                          onClick={() => setReplyMode('auto')}
                          className={`rounded-md px-2 py-1 font-medium ${
                            effectiveReplyMode === 'qa'
                              ? 'bg-[#405CF5] text-white'
                              : 'text-[#647087]'
                          }`}
                        >
                          Answer Q&amp;A
                        </button>
                        <button
                          type="button"
                          onClick={() => setReplyMode('agent')}
                          className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium ${
                            effectiveReplyMode === 'agent'
                              ? 'bg-[#405CF5] text-white'
                              : 'text-[#647087]'
                          }`}
                        >
                          <Bot className="h-3 w-3" />
                          Agent Co-Pilot
                        </button>
                      </div>
                    )}
                    {suggestedActions.slice(0, 3).map((action) => (
                      <button
                        key={action.id}
                        type="button"
                        title={action.reason}
                        disabled={isWorking}
                        onClick={() => handleRunAgent(action.prompt)}
                        className="inline-flex items-center gap-1 rounded-lg border border-[#E7EAF2] bg-white px-2.5 py-1 text-[11px] font-medium text-[#4D5871] hover:border-[#405CF5]/50 hover:text-[#405CF5] disabled:opacity-40"
                      >
                        <Wand2 className="h-3 w-3 text-[#8B7CF6]" />
                        {action.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex items-center gap-2 rounded-2xl border border-[#E7EAF2] bg-white px-4 py-2.5 shadow-xs">
                  <input
                    type="text"
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        handleSubmitReply();
                      }
                    }}
                    placeholder={
                      effectiveReplyMode === 'qa' && currentQuestion
                        ? 'Or type your own answer to this discovery question...'
                        : 'Ask BriefMind Agent to audit gaps, edit specs, or update the 12-section brief...'
                    }
                    className="flex-1 bg-transparent text-sm text-[#172033] placeholder-[#8C96AA] focus:outline-none"
                  />
                  <button
                    type="button"
                    disabled={!inputText.trim() || isWorking}
                    onClick={handleSubmitReply}
                    className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#405CF5] text-white disabled:opacity-35"
                  >
                    {isWorking ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <ArrowUp className="h-4 w-4" />
                    )}
                  </button>
                </div>
              </div>
            </div>
          </>
        )}
      </div>

      {/* Right Artifact Side Panel */}
      <AnimatePresence initial={false}>
        {!showLanding && artifactOpen && (
          <motion.aside
            initial={{ width: 0, opacity: 0 }}
            animate={{ width: 420, opacity: 1 }}
            exit={{ width: 0, opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="hidden h-full shrink-0 flex-col border-l border-[#E7EAF2] bg-white lg:flex overflow-hidden"
          >
            <div className="flex items-center justify-between border-b border-[#E7EAF2] px-4 py-2.5">
              <div className="flex gap-1 rounded-lg bg-[#F8F9FC] p-1">
                <button
                  type="button"
                  onClick={() => setArtifactTab('requirements')}
                  className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                    artifactTab === 'requirements'
                      ? 'bg-white text-[#172033] shadow-2xs'
                      : 'text-[#647087]'
                  }`}
                >
                  Requirements ({activeProject.requirements.length})
                </button>
                <button
                  type="button"
                  onClick={() => setArtifactTab('brief')}
                  className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                    artifactTab === 'brief'
                      ? 'bg-white text-[#172033] shadow-2xs'
                      : 'text-[#647087]'
                  }`}
                >
                  12-Section Brief
                </button>
              </div>

              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={handleExportPdf}
                  title="Export PDF"
                  className="inline-flex items-center gap-1 rounded-lg border border-[#E7EAF2] px-2.5 py-1 text-xs font-medium text-[#172033] hover:bg-[#F8F9FC]"
                >
                  <Download className="h-3.5 w-3.5 text-[#405CF5]" />
                  <span>PDF</span>
                </button>
                <button
                  type="button"
                  onClick={() => navigate(`/brief/${activeProject.id}`)}
                  title="Open full brief"
                  className="rounded-lg p-1.5 text-[#647087] hover:bg-[#F3F5FA]"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            {artifactTab === 'requirements' ? (
              <div className="flex flex-1 flex-col overflow-hidden">
                <div className="border-b border-[#F1F4FA] px-4 py-3">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-[#647087]">Clarity coverage</span>
                    <span className="font-semibold text-[#172033]">
                      {activeProject.clarity_score}%
                    </span>
                  </div>
                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[#F1F4FA]">
                    <div
                      className="h-full rounded-full bg-[#405CF5] transition-all"
                      style={{ width: `${activeProject.clarity_score}%` }}
                    />
                  </div>
                </div>

                <div className="flex-1 space-y-2.5 overflow-y-auto p-4">
                  {activeProject.requirements.map((req) => (
                    <div
                      key={req.id}
                      className="rounded-xl border border-[#E7EAF2] bg-[#FAFBFD] p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span
                            className={`h-2 w-2 rounded-full ${
                              REQ_DOT[req.status] || REQ_DOT.UNVERIFIED
                            }`}
                          />
                          <span className="text-[11px] font-medium text-[#647087]">
                            {req.category} · {REQ_LABEL[req.status] || req.status}
                          </span>
                        </div>
                        {req.status !== 'CONFIRMED' && (
                          <button
                            type="button"
                            onClick={() =>
                              updateRequirement(activeProject.id, req.id, {
                                status: 'CONFIRMED',
                                approved: true,
                              }).catch((error) =>
                                setRequestError(error?.response?.data?.detail || error.message)
                              )
                            }
                            className="inline-flex items-center gap-1 rounded-md bg-white px-2 py-0.5 text-[11px] font-medium text-[#405CF5] border border-[#E7EAF2] hover:border-[#405CF5]"
                          >
                            <Check className="h-3 w-3" />
                            <span>Approve</span>
                          </button>
                        )}
                      </div>
                      <p className="mt-1.5 text-xs leading-relaxed text-[#172033]">
                        {req.statement}
                      </p>
                      <div className="mt-1.5 text-[10px] text-[#8C96AA]">
                        {req.provenance}
                      </div>
                    </div>
                  ))}
                </div>

                <div className="space-y-2 border-t border-[#E7EAF2] p-3.5">
                  <button
                    type="button"
                    onClick={handleCompile}
                    disabled={isWorking}
                    className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-[#405CF5] py-2 text-xs font-semibold text-white hover:bg-[#344EDB] disabled:opacity-50"
                  >
                    <FileText className="h-3.5 w-3.5" />
                    <span>Compile 12-Section Brief</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => navigate(`/build?fromProject=${activeProject.id}`)}
                    className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-[#E7EAF2] bg-[#F8F9FC] py-2 text-xs font-semibold text-[#172033] hover:border-[#405CF5] hover:text-[#405CF5]"
                  >
                    <Code2 className="h-3.5 w-3.5" />
                    <span>Build App in Code Studio</span>
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex-1 overflow-y-auto p-5 space-y-5">
                {briefSections.map((sec) => (
                  <div
                    key={sec.key}
                    className="border-b border-[#F1F4FA] pb-4 last:border-none"
                  >
                    <h4 className="text-xs font-semibold text-[#405CF5]">
                      {String(sec.number).padStart(2, '0')}. {sec.title}
                    </h4>
                    <div className="markdown-body mt-1.5 text-xs">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {sec.content}
                      </ReactMarkdown>
                    </div>
                  </div>
                ))}
                {briefSections.length === 0 && (
                  <p className="text-xs leading-5 text-[#647087]">
                    The agent-generated brief will appear here after you complete discovery and compile it.
                  </p>
                )}
              </div>
            )}
          </motion.aside>
        )}
      </AnimatePresence>
    </div>
  );
}
