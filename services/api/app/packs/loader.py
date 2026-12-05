"""Load action pack metadata and resolve tool declarations from the frozen contract."""

import json
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.mcp.registry import REQUIRED_ACCESS
from app.tool_models import TOOL_MODELS, ToolInput

ROOT = Path(__file__).resolve().parents[4]


class PackModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ToolDeclaration(PackModel):
    name: str
    description: str
    parameters: dict[str, object]
    returns: dict[str, object] | None = None

    @property
    def input_model(self) -> type[ToolInput]:
        return TOOL_MODELS[self.name][0]

    @property
    def result_type(self) -> object:
        return TOOL_MODELS[self.name][1]


class PolicyRule(PackModel):
    id: str
    tier: Literal["T0", "T1", "T2", "T3"]
    check: str
    params: dict[str, int] = Field(default_factory=dict)


class ConfidencePolicy(PackModel):
    weights: dict[str, float]
    reask_below: float
    read_back_always: bool


class MatchingPolicy(PackModel):
    fuzzy_score_cutoff: float = Field(ge=0.0, lt=1.0)


class ResolutionWeights(PackModel):
    text: float = Field(gt=0, le=1)
    route: float = Field(ge=0, le=1)
    history: float = Field(ge=0, le=1)
    recency: float = Field(ge=0, le=1)
    last_mentioned: float = Field(ge=0, le=1)


class ResolutionPolicy(PackModel):
    weights: ResolutionWeights
    proceed_margin: float = Field(gt=0)
    yes_no_margin: float = Field(gt=0)
    min_proceed_text: float = Field(gt=0, le=1)


class ApprovalPolicy(PackModel):
    approver: str
    channel: str
    timeout_minutes: int
    on_timeout: str


class PackUi(PackModel):
    rep_screen_title: str
    draft_labels: dict[str, str]
    erp_pages: list[str]


class ActionPack(PackModel):
    id: str
    version: int
    persona: str
    languages: list[str]
    system_of_record: str
    tools_ref: str
    tools: dict[str, ToolDeclaration]
    matching: MatchingPolicy | None = None
    disambiguation: dict[
        Literal["customer", "sku", "delivery", "pending_approval"], ResolutionPolicy
    ] = Field(default_factory=dict)
    lexicon: dict[str, dict[str, list[str] | int]]
    validation_rules: list[PolicyRule]
    confidence: ConfidencePolicy
    approval: ApprovalPolicy
    ui: PackUi
    prompt_fragments: dict[str, str]
    # Read-only tools the model may call to answer questions (D-78), named in the contract.
    read_tools: list[str] = Field(default_factory=list)
    # Read tools that stand in for `read_tools` when DATA_TOOLS is on (D-94), named in the contract.
    data_tools: list[str] = Field(default_factory=list)
    # Tools served over MCP, by access class (docs/MCP_ARCHITECTURE.md): read changes nothing,
    # draft only changes the session's draft, gated writes through the engine behind a host gate.
    access: dict[str, Literal["read", "draft", "gated"]] = Field(default_factory=dict)
    # The subset that may be served to a client with no rep present (read tools only).
    http_tools: list[str] = Field(default_factory=list)
    # A voice turn with this many real words is a question for the model, not noise (D-77).
    open_question_min_words: int = Field(default=3, ge=2)
    # ...and has at least one of these (a question word or a noun the read tools answer).
    open_question_words: list[str] = Field(default_factory=list)


def load_pack(pack_id: str) -> ActionPack:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", pack_id):
        raise ValueError(f"Unknown action pack: {pack_id}")
    file = ROOT / "packs" / pack_id / "pack.yaml"
    if not file.is_file():
        raise ValueError(f"Unknown action pack: {pack_id}")

    raw = yaml.safe_load(file.read_text(encoding="utf-8"))
    tools_ref = f"contracts/tools.json#/packs/{pack_id}"
    if not isinstance(raw, dict) or raw.get("id") != pack_id or raw.get("tools_ref") != tools_ref:
        raise ValueError(f"Invalid id or tools_ref in action pack: {pack_id}")

    contract = json.loads((ROOT / "contracts" / "tools.json").read_text(encoding="utf-8"))
    declarations = TypeAdapter(list[ToolDeclaration]).validate_python(
        contract["packs"][pack_id]["tools"]
    )
    tools = {tool.name: tool for tool in declarations}
    if len(tools) != len(declarations) or tools.keys() - TOOL_MODELS.keys():
        raise ValueError(f"Duplicate or unregistered tools in action pack: {pack_id}")
    pack = ActionPack.model_validate({**raw, "tools": tools})
    if set(pack.read_tools) - tools.keys():
        raise ValueError(f"read_tools not declared in the contract for pack: {pack_id}")
    if set(pack.data_tools) - tools.keys() or any(
        REQUIRED_ACCESS.get(name) != "read" for name in pack.data_tools
    ):
        raise ValueError(f"data_tools must be declared read tools for pack: {pack_id}")
    check_access(pack)
    return pack


def check_access(pack: ActionPack) -> None:
    """A pack may serve only handled tools, each with exactly the class the registry requires."""
    if set(pack.access) - pack.tools.keys() or set(pack.http_tools) - pack.tools.keys():
        raise ValueError(f"MCP tools not declared in the contract for pack: {pack.id}")
    for name, access in pack.access.items():
        required = REQUIRED_ACCESS.get(name)
        if required is not None and access != required:
            raise ValueError(f"{name} must be {required}, not {access}, in pack: {pack.id}")
    for name in pack.http_tools:
        if pack.access.get(name) != "read" or REQUIRED_ACCESS.get(name) != "read":
            raise ValueError(f"{name} is not a read tool and cannot be in http_tools: {pack.id}")
    if pack.access and set(pack.read_tools) - {n for n, a in pack.access.items() if a == "read"}:
        raise ValueError(f"read_tools must be tagged read in access for pack: {pack.id}")
