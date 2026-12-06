from typing import Literal, Optional, List
from pydantic import BaseModel, Field

RequirementStatus = Literal['CONFIRMED', 'MISSING', 'CONFLICT', 'UNVERIFIED']
ProvenanceType = Literal[
    'Client Stated',
    'Clarified in Q&A',
    'Unresolved Gap',
    'AI Assumption',
]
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
    is_blocker: bool = False
    approved: bool = False
    depends_on: List[str] = Field(default_factory=list)


class SmartQuestion(BaseModel):
    id: str
    target_req_id: Optional[str] = None
    category: str = 'General'
    prompt: str
    options: List[str] = Field(default_factory=list)
    allow_custom: bool = True
    answered: bool = False
    selected_option: Optional[str] = None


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
    pm_owner: str = '@Paula'
    eng_lead: str = '@Edward'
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
    pm_owner: str = '@Paula'
    eng_lead: str = '@Edward'


class AnswerQuestionRequest(BaseModel):
    question_id: str
    answer: str = Field(..., min_length=1)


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
