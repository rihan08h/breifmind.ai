from typing import Any, Literal, Optional, List
from pydantic import BaseModel, Field

RequirementStatus = Literal['CONFIRMED', 'MISSING', 'CONFLICT', 'UNVERIFIED', 'DEFERRED']
ProvenanceType = Literal[
    'Client Stated',
    'Clarified in Q&A',
    'Unresolved Gap',
    'AI Assumption',
    'Delegated to Agent',
]
RequirementPriority = Literal['critical', 'optional', 'deferred']
WorkflowStage = Literal['INTAKE', 'INTERVIEW', 'VALIDATION', 'COMPILED']


class RequirementNode(BaseModel):
    id: str
    code: str
    category: str
    statement: str
    rationale: str = ''
    status: RequirementStatus = 'CONFIRMED'
    provenance: ProvenanceType = 'Client Stated'
    source_turn: int = 1
    source_quote: Optional[str] = None
    is_blocker: bool = False
    approved: bool = False
    depends_on: List[str] = Field(default_factory=list)
    topic_key: Optional[str] = None
    priority: RequirementPriority = 'critical'
    delegated: bool = False
    delegation_note: Optional[str] = None
    acceptance_criteria: List[str] = Field(default_factory=list)


class SmartQuestion(BaseModel):
    id: str
    target_req_id: Optional[str] = None
    category: str = 'General'
    prompt: str
    options: List[str] = Field(default_factory=list)
    allow_custom: bool = True
    answered: bool = False
    selected_option: Optional[str] = None
    topic_key: Optional[str] = None
    delegation_allowed: bool = True


class ConflictItem(BaseModel):
    id: str
    node_a_id: str
    node_b_id: str
    node_a_statement: str
    node_b_statement: str
    description: str
    resolution_options: List[str] = Field(default_factory=list)
    resolved: bool = False
    resolution_choice: Optional[str] = None


class BriefSection(BaseModel):
    number: int
    key: str
    title: str
    content: str


class ProjectSummary(BaseModel):
    id: str
    title: str
    domain: str
    original_prompt: str
    stage: WorkflowStage
    clarity_score: int
    confirmed_count: int
    missing_count: int
    conflict_count: int
    created_at: str
    updated_at: str


class ProjectRecord(BaseModel):
    id: str
    title: str
    domain: str
    original_prompt: str
    discovery_summary: str = ''
    pm_owner: str = ''
    eng_lead: str = ''
    stage: WorkflowStage = 'INTERVIEW'
    clarity_score: int = 0
    turn_count: int = 1
    requirements: List[RequirementNode] = Field(default_factory=list)
    questions: List[SmartQuestion] = Field(default_factory=list)
    conflicts: List[ConflictItem] = Field(default_factory=list)
    sections: List[BriefSection] = Field(default_factory=list)
    created_at: str
    updated_at: str


class AnalyzePromptRequest(BaseModel):
    prompt: str = Field(..., min_length=3)
    title: Optional[str] = None
    domain_hint: Optional[str] = None
    pm_owner: str = ''
    eng_lead: str = ''
    preferred_model: Optional[str] = None
    agent_mode: Optional[str] = None


class AnswerQuestionRequest(BaseModel):
    question_id: str
    answer: str = Field(..., min_length=1)
    preferred_model: Optional[str] = None
    agent_mode: Optional[str] = None


class UpdateRequirementRequest(BaseModel):
    statement: Optional[str] = None
    category: Optional[str] = None
    status: Optional[RequirementStatus] = None
    approved: Optional[bool] = None
    rationale: Optional[str] = None


class CreateRequirementRequest(BaseModel):
    code: Optional[str] = None
    category: str = 'Functional'
    statement: str = Field(..., min_length=3)
    rationale: str = ''
    status: RequirementStatus = 'CONFIRMED'
    is_blocker: bool = False


class ResolveConflictRequest(BaseModel):
    resolution_choice: str = Field(..., min_length=1)
    keep_statement: Optional[str] = None


class CompileBriefRequest(BaseModel):
    allow_open_gaps: bool = True


class UpdateSectionRequest(BaseModel):
    content: str


class UpdateProjectMetaRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=160)
    pm_owner: Optional[str] = Field(default=None, max_length=160)
    eng_lead: Optional[str] = Field(default=None, max_length=160)


class CodeAgentMessage(BaseModel):
    role: Literal['user', 'assistant']
    content: str = Field(..., min_length=1, max_length=16000)


class CodeAgentRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    project_id: Optional[str] = None
    linked_project_id: Optional[str] = None
    history: List[CodeAgentMessage] = Field(default_factory=list, max_length=20)
    task: Literal['coding', 'debugging'] = 'coding'
    preferred_model: Optional[str] = None
    agent_mode: Optional[str] = None


class AgentToolTraceItem(BaseModel):
    tool: str
    server: str = ''
    args: dict[str, Any] = Field(default_factory=dict)
    result_preview: str = ''
    status: Literal['ok', 'error'] = 'ok'


class ProjectAgentMessage(BaseModel):
    role: Literal['user', 'assistant']
    content: str
    tool_trace: List[AgentToolTraceItem] = Field(default_factory=list)
    model_used: Optional[str] = None
    created_at: str = ''


class ProjectAgentRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    history: List[CodeAgentMessage] = Field(default_factory=list, max_length=20)
    preferred_model: Optional[str] = None
    agent_mode: Optional[str] = None


class ProjectAgentResponse(BaseModel):
    project_id: str
    answer: str
    tool_trace: List[AgentToolTraceItem] = Field(default_factory=list)
    model_used: str
    project: ProjectRecord
    messages: List[ProjectAgentMessage] = Field(default_factory=list)


class AgentBuildRecord(BaseModel):
    id: str
    linked_project_id: Optional[str] = None
    created_by: Optional[str] = Field(default=None, exclude=True)
    title: str
    files: List[str] = Field(default_factory=list)
    messages: List[ProjectAgentMessage] = Field(default_factory=list)
    tool_trace: List[AgentToolTraceItem] = Field(default_factory=list)
    model_used: str = ''
    created_at: str
    updated_at: str


class BuildFromBriefRequest(BaseModel):
    message: Optional[str] = None
    build_id: Optional[str] = None
    mode: Literal['verified', 'prototype'] = 'verified'


class UpdateGeneratedFileRequest(BaseModel):
    content: str


class ModelProbeRequest(BaseModel):
    model: Optional[str] = Field(default=None, max_length=120)


class ReviewRequirementRequest(BaseModel):
    decision: Literal['approve', 'reject', 'defer']
    note: str = Field(default='', max_length=1000)


class CreateBriefVersionRequest(BaseModel):
    note: str = Field(default='', max_length=500)


class StartPipelineRequest(BaseModel):
    execute_in_sandbox: bool = True
    max_repair_attempts: int = Field(default=2, ge=0, le=5)
    mode: Literal['verified', 'prototype'] = 'verified'


class InitBuildWorkspaceRequest(BaseModel):
    linked_project_id: Optional[str] = None
    title: Optional[str] = None


class CreateAgentTaskRequest(BaseModel):
    project_id: Optional[str] = None
    build_id: Optional[str] = None
    title: str = Field(..., min_length=2, max_length=200)
    mode: Literal['planning', 'execution'] = 'planning'
    model_preference: str = Field(default='auto', max_length=120)
    prompt: str = Field(default='', max_length=8000)


class RevertWorkspaceFileRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=240)
