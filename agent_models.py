"""Contracts shared by the supervisor, specialists, and HTTP API."""
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

AgentName = str
Status = Literal['completed', 'partial', 'needs_input', 'unsupported', 'failed']

class PlannedTask(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request: str = Field(min_length=1, max_length=4000)
    id: str = Field(default='', pattern=r'^$|^[a-z][a-z0-9_]{0,39}$')
    depends_on: list[str] = Field(default_factory=list, max_length=11)
    for_each: str = ''
    collection_field: str = Field(default='', max_length=120)
    item_field: str = Field(default='', max_length=80)
    item_request: str = Field(default='', max_length=1000)

class TaskPlan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tasks: list[PlannedTask] = Field(min_length=1, max_length=12)

    @model_validator(mode='after')
    def check_dependencies(self):
        seen = set()
        for index, task in enumerate(self.tasks):
            task.id = task.id or f'task_{index + 1}'
            if task.id in seen or len(set(task.depends_on)) != len(task.depends_on):
                raise ValueError('Task IDs and dependencies must be unique.')
            if not set(task.depends_on) <= seen:
                raise ValueError('A task may depend only on earlier tasks.')
            if task.for_each and task.for_each not in task.depends_on:
                raise ValueError('A for_each source must be a dependency.')
            if task.item_field and not task.for_each:
                raise ValueError('item_field requires for_each.')
            if task.collection_field and not task.for_each:
                raise ValueError('collection_field requires for_each.')
            if task.item_request and (not task.for_each or task.item_request.count('{value}') != 1):
                raise ValueError('item_request requires for_each and exactly one {value} placeholder.')
            seen.add(task.id)
        return self

class AgentResult(BaseModel):
    agent: AgentName
    status: Status
    message: str
    tools_used: list[str] = Field(default_factory=list)
    tool_data: Any = Field(default=None, exclude=True)

class RoutingDecision(BaseModel):
    target: str

class ToolDecision(BaseModel):
    action: Literal['call_tool', 'ask_input', 'unsupported']
    tool_id: str = ''
    arguments: dict[str, Any] = Field(default_factory=dict)
    question: str = ''
    reason: str = ''

class Attempt(BaseModel):
    agent: AgentName
    status: Status

class RunStep(BaseModel):
    kind: Literal['agent', 'tool']
    id: str
    name: str
    status: Literal['selected', 'completed']
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_preview: str = ''
    task_index: int | None = None
    item_index: int | None = None
    item_label: str = ''

class TaskOutcome(BaseModel):
    id: str = ''
    request: str
    depends_on: list[str] = Field(default_factory=list)
    for_each: str = ''
    item_count: int = 0
    status: Status
    message: str
    agent: str
    agent_name: str = 'Orchestrator'
    tools_used: list[str] = Field(default_factory=list)
    attempts: list[Attempt] = Field(default_factory=list)
    trace: list[RunStep] = Field(default_factory=list)

class ChatResponse(BaseModel):
    status: Status
    message: str
    agent: str
    agent_name: str = "Orchestrator"
    tools_used: list[str] = Field(default_factory=list)
    attempts: list[Attempt] = Field(default_factory=list)
    trace: list[RunStep] = Field(default_factory=list)
    tasks: list[TaskOutcome] = Field(default_factory=list)
    tool_data: Any = Field(default=None, exclude=True)
