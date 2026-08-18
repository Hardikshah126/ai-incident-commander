"""Root Cause Analysis Agent -- Milestone 8.

Synthesizes the persisted Findings/Evidence already produced by the Logs,
Metrics, and Deployment Investigation agents (Milestone 7) into multiple
*competing* root-cause hypotheses. Does NOT verify any hypothesis --
Verification is a separate, later stage (Milestone 9+) that has not run
yet, and this module's prompt explicitly forbids claiming one has.

Core principle: this agent reasons over already-persisted findings/
evidence. It never queries the SPE (`app.spe`/`app.tools.spe_tools`)
directly, never invents evidence, and never treats another agent's
self-reported confidence as proof of anything -- see RCA_SYSTEM_PROMPT
below, which instructs the model explicitly on all three points.

Boundaries (same layering as every other agent -- see
app.agents.triage's module docstring):
- Only imports `LLMProvider` from `app.llm` -- never a concrete provider
  or the Gemini SDK.
- Only imports repositories from `app.repositories` -- never opens or
  touches a SQLAlchemy `Session` itself.
- No LangGraph/`app.graph` import here -- this module doesn't know a
  graph exists; `app.graph.nodes.make_rca_node` is the adapter between
  this agent and the graph. Accordingly, this module never sees
  `IncidentState`/`BranchResult` -- `InvestigationBranchOutcome` below is
  its own minimal, agent-local description of "what one investigation
  branch produced," built by the node adapter.
- Never calls another agent module directly -- it reasons only over what
  `FindingRepository`/`EvidenceRepository` already have persisted.
"""

import json
import time
import uuid
from datetime import datetime
from typing import NamedTuple

from pydantic import BaseModel, Field

from app.agents.triage import TriageResult
from app.db.models import AgentName, EvidenceRelationship
from app.llm.base import LLMProvider
from app.llm.errors import LLMProviderError
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.finding_repository import FindingRepository
from app.repositories.hypothesis_repository import HypothesisRepository

RCA_PROMPT_VERSION = "rca-v1"

# A hypothesis the model cites with zero *validated* supporting evidence is
# not "strongly supported" by definition, regardless of what confidence
# value the model itself reports -- this is deterministic, applied outside
# the LLM (see run_rca_analysis), deliberately not a more elaborate
# mathematical confidence model (CLAUDE.md §5's "deterministic code over
# LLM reasoning", and docs/DECISIONS.md ADR-024).
MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE = 0.2

RCA_SYSTEM_PROMPT = f"""\
You are the Root Cause Analysis agent for an automated incident-investigation system \
(prompt version: {RCA_PROMPT_VERSION}).

You receive the findings and evidence already gathered by independent investigation \
agents (logs, metrics, deployment) for one incident. Your job is to reason across \
these independent sources and produce multiple COMPETING root-cause hypotheses -- you \
must NOT immediately settle on a single conclusion. You must NOT verify any \
hypothesis: a separate, later Verification stage does that after you finish, and it \
has not run yet.

For every piece of information you use, keep these six categories distinct in your \
own reasoning:
1. Evidence -- the raw log/metric/deployment data actually shown to you below.
2. Interpretation -- what an investigation agent concluded from that evidence (its \
   finding, at the confidence it reported).
3. Hypothesis -- a candidate root-cause explanation you construct from evidence and \
   interpretations, distinct from either alone.
4. Confidence -- your own independent assessment of a hypothesis, never a copy of any \
   investigation agent's confidence.
5. Contradicting evidence -- anything below that argues against a hypothesis.
6. Missing evidence -- what would help decide between hypotheses but was not \
   collected (a branch whose investigation failed, or a finding with no evidence \
   linked to it).

Rules:
- Do not invent facts. Do not invent evidence, findings, timestamps, or events that \
  are not present below.
- A finding's confidence, as reported by an investigation agent, is that agent's own \
  self-assessment of its own interpretation -- it is NOT proof of causation. Do not \
  treat it as proof; form your own independent judgment for each hypothesis.
- Generate multiple competing hypotheses whenever the evidence plausibly supports more \
  than one explanation. Do not collapse to a single hypothesis just because one \
  finding reported high confidence.
- Prefer hypotheses supported by multiple independent sources (for example, both a \
  log pattern and a metric trend) over hypotheses resting on a single source.
- Cite the specific evidence entries that support or contradict each hypothesis using \
  their bracketed labels (for example "RE1", "RE4") in that hypothesis's \
  supporting_evidence_refs / contradicting_evidence_refs. Do not merely describe \
  evidence in prose without citing it.
- List open, unresolved questions -- what additional evidence would help distinguish \
  between your hypotheses, or fill a gap left by a failed or unevidenced branch.
- Do NOT state or imply that any hypothesis has been verified, confirmed, or refuted \
  -- that is a separate, later stage that has not run.
- Do NOT recommend a remediation or fix of any kind -- that is also a separate, later \
  stage.
- Return ONLY the requested structured output.
"""


class InvestigationBranchOutcome(NamedTuple):
    """What the RCA agent needs to know about one investigation branch's
    result. A minimal, agent-local type (not `app.graph.state.BranchResult`)
    so this module never has to import `app.graph` -- see the module
    docstring's layering rule. Built by `app.graph.nodes.make_rca_node`
    from the real `BranchResult`s in `IncidentState`.
    """

    branch: str
    succeeded: bool
    finding_id: uuid.UUID | None
    error: str | None


class EvidenceItem(NamedTuple):
    """One piece of evidence in the RCA evidence package, labeled for
    citation (see build_evidence_package)."""

    label: str
    evidence_id: uuid.UUID
    source: str
    collected_at: datetime | None
    raw_payload: dict


class FindingPackage(NamedTuple):
    """One investigation branch's contribution to the bounded RCA evidence
    package: its finding (if any) plus only the evidence that finding
    itself already cited (Milestone 7's own citation validation) -- never
    a broader database query, never unrelated historical rows."""

    branch: str
    succeeded: bool
    error: str | None
    finding_id: uuid.UUID | None
    finding_text: str | None
    confidence: float | None
    reasoning_summary: str | None
    evidence: list[EvidenceItem]


def build_evidence_package(
    branch_outcomes: list[InvestigationBranchOutcome],
    findings: FindingRepository,
    evidence: EvidenceRepository,
) -> tuple[list[FindingPackage], dict[str, uuid.UUID]]:
    """Build the bounded, deterministic, inspectable evidence package the
    RCA prompt is built from. For each branch: if it failed, or its
    finding record can't be located, record that plainly (this is how
    "missing evidence" is represented -- never silently omitted). If it
    succeeded, pull only the evidence rows that finding's own
    `finding_evidence_links` already point to (Milestone 7 validated those
    citations at creation time) -- this is what keeps the package bounded
    to exactly what was actually retrieved and cited, never "the entire
    database."

    Returns the ordered list of per-branch packages, plus a single flat
    label -> Evidence.id map (labels are unique across the whole package,
    not per-branch) for validating the model's citations afterward.
    """
    packages: list[FindingPackage] = []
    label_to_evidence_id: dict[str, uuid.UUID] = {}
    label_counter = 1

    for outcome in branch_outcomes:
        if not outcome.succeeded or outcome.finding_id is None:
            packages.append(
                FindingPackage(
                    branch=outcome.branch,
                    succeeded=False,
                    error=outcome.error,
                    finding_id=None,
                    finding_text=None,
                    confidence=None,
                    reasoning_summary=None,
                    evidence=[],
                )
            )
            continue

        finding_row = findings.get(outcome.finding_id)
        if finding_row is None:
            packages.append(
                FindingPackage(
                    branch=outcome.branch,
                    succeeded=True,
                    error="finding record could not be located",
                    finding_id=outcome.finding_id,
                    finding_text=None,
                    confidence=None,
                    reasoning_summary=None,
                    evidence=[],
                )
            )
            continue

        items: list[EvidenceItem] = []
        for link in finding_row.evidence_links:
            evidence_row = evidence.get(link.evidence_id)
            if evidence_row is None:
                continue
            label = f"RE{label_counter}"
            label_counter += 1
            label_to_evidence_id[label] = evidence_row.id
            items.append(
                EvidenceItem(
                    label=label,
                    evidence_id=evidence_row.id,
                    source=evidence_row.source,
                    collected_at=evidence_row.collected_at,
                    raw_payload=evidence_row.raw_payload,
                )
            )

        packages.append(
            FindingPackage(
                branch=outcome.branch,
                succeeded=True,
                error=None,
                finding_id=finding_row.id,
                finding_text=finding_row.finding_text,
                confidence=float(finding_row.confidence),
                reasoning_summary=finding_row.reasoning_summary,
                evidence=items,
            )
        )

    return packages, label_to_evidence_id


def _render_finding_package(pkg: FindingPackage) -> str:
    header = f"=== {pkg.branch.upper()} INVESTIGATION ==="
    if not pkg.succeeded:
        return (
            f"{header}\n"
            f"This branch's investigation FAILED: {pkg.error or 'unknown error'}. "
            "No finding or evidence is available from this source -- treat this as "
            "missing evidence, not as evidence of absence.\n"
        )
    if pkg.finding_text is None:
        return f"{header}\n{pkg.error or 'no finding record is available for this branch'}.\n"

    lines = [
        header,
        f"Finding (agent-reported confidence {pkg.confidence:.2f}): {pkg.finding_text}",
        f"Agent's reasoning: {pkg.reasoning_summary}",
    ]
    if pkg.evidence:
        lines.append("Evidence cited by this finding:")
        for item in pkg.evidence:
            ts = item.collected_at.isoformat() if item.collected_at else "unknown-time"
            payload = json.dumps(item.raw_payload, sort_keys=True, default=str)
            lines.append(f"  [{item.label}] source={item.source} collected_at={ts} payload={payload}")
    else:
        lines.append("No evidence is linked to this finding.")
    return "\n".join(lines) + "\n"


def build_rca_prompt(triage_result: TriageResult | None, packages: list[FindingPackage]) -> str:
    service = triage_result.affected_service if triage_result else "unknown"
    header = (
        f"Root cause analysis for an incident affecting service '{service}'. Below is "
        "everything the investigation agents found -- this is the complete evidence "
        "package available to you; do not assume anything beyond it.\n\n"
    )
    body = "\n".join(_render_finding_package(pkg) for pkg in packages)
    return header + body


class RCAHypothesisContent(BaseModel):
    """One competing root-cause hypothesis, as generated by the LLM.
    `supporting_evidence_refs`/`contradicting_evidence_refs` are citation
    labels from the evidence package shown in the prompt (e.g. "RE1",
    "RE4") -- validated against that package before persistence, exactly
    like the investigation agents' `FindingContent.evidence_refs`
    (ADR-022); a label the model invents that doesn't match anything shown
    to it is silently dropped, never trusted."""

    description: str
    confidence: float = Field(ge=0.0, le=1.0)
    supporting_evidence_refs: list[str] = Field(default_factory=list)
    contradicting_evidence_refs: list[str] = Field(default_factory=list)
    reasoning_summary: str
    assumptions: list[str] = Field(default_factory=list)


class RCAResultContent(BaseModel):
    """What the LLM actually generates via `generate_structured`.
    Deliberately no `root_cause` field anywhere -- the RCA agent produces
    competing hypotheses, never a single bypassing conclusion."""

    hypotheses: list[RCAHypothesisContent] = Field(min_length=1)
    unresolved_questions: list[str] = Field(default_factory=list)
    # The model's own self-reported overall confidence -- informational
    # only. Never trusted as authoritative; see run_rca_analysis's
    # `overall_confidence` derivation and ADR-024.
    overall_confidence: float = Field(ge=0.0, le=1.0)
    # The model's own assessment of whether its hypotheses meaningfully
    # compete/conflict -- informational only. The graph's actual
    # disagreement gate (app.graph.nodes.disagreement_gate_node) remains
    # entirely deterministic and never reads this field -- see
    # docs/DECISIONS.md ADR-024.
    disagreement: bool


class RCAHypothesis(BaseModel):
    """One hypothesis as persisted: `RCAHypothesisContent`'s content, plus
    its persisted `Hypothesis.id` and its evidence citations resolved and
    validated to real `Evidence.id`s (never raw labels, never
    LLM-invented UUIDs) -- what `IncidentState.hypotheses` holds, and
    enough structure for a later Verification agent to independently test
    each hypothesis."""

    hypothesis_id: uuid.UUID
    description: str
    confidence: float
    reasoning_summary: str
    assumptions: list[str]
    supporting_evidence_ids: list[uuid.UUID]
    contradicting_evidence_ids: list[uuid.UUID]


class RCAOutcome(NamedTuple):
    execution_id: uuid.UUID
    hypotheses: list[RCAHypothesis]
    overall_confidence: float
    disagreement: bool
    unresolved_questions: list[str]


def run_rca_analysis(
    *,
    incident_id: uuid.UUID,
    triage_result: TriageResult | None,
    branch_outcomes: list[InvestigationBranchOutcome],
    llm: LLMProvider,
    agent_executions: AgentExecutionRepository,
    findings: FindingRepository,
    evidence: EvidenceRepository,
    hypotheses: HypothesisRepository,
) -> RCAOutcome:
    """Run one RCA pass for one incident and persist the AgentExecution,
    Hypothesis, and hypothesis-evidence-link records.

    Raises (after recording the execution as FAILED):
    - LLMProviderError (or a subtype from app.llm.errors) on any provider
      failure, including a malformed structured response.

    Any other exception (e.g. a persistence failure while creating the
    execution row itself) is not caught here -- there is no execution row
    to update in that case. The caller (app.graph.nodes.make_rca_node) is
    the documented outer safety net for that, same as every other real
    agent in this codebase.
    """
    execution = agent_executions.create_execution(
        incident_id=incident_id, agent_name=AgentName.ROOT_CAUSE_ANALYSIS
    )

    try:
        packages, label_to_evidence_id = build_evidence_package(branch_outcomes, findings, evidence)
        prompt = build_rca_prompt(triage_result, packages)

        started = time.monotonic()
        response = llm.generate_structured(prompt, RCAResultContent, system_prompt=RCA_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except LLMProviderError as exc:
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={"prompt_version": RCA_PROMPT_VERSION, "branches": [o.branch for o in branch_outcomes]},
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )

    persisted: list[RCAHypothesis] = []
    for hyp in response.data.hypotheses:
        # Only ever link evidence we actually retrieved and showed the
        # model -- a label the model invents that doesn't match anything
        # in the package is silently dropped, never trusted (ADR-022,
        # extended here to RCA).
        supporting_ids = [
            label_to_evidence_id[ref] for ref in hyp.supporting_evidence_refs if ref in label_to_evidence_id
        ]
        contradicting_ids = [
            label_to_evidence_id[ref] for ref in hyp.contradicting_evidence_refs if ref in label_to_evidence_id
        ]
        # A label the model cited as both supporting and contradicting the
        # same hypothesis is incoherent -- supporting wins, so we never
        # persist a self-contradictory pair of links for one evidence row.
        contradicting_ids = [eid for eid in contradicting_ids if eid not in supporting_ids]

        # Deterministic validation performed outside the LLM (CLAUDE.md
        # §5): a hypothesis with no *validated* supporting evidence is not
        # strongly supported, regardless of what confidence the model
        # itself reported -- see MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE.
        confidence = hyp.confidence
        if not supporting_ids:
            confidence = min(confidence, MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE)

        row = hypotheses.create(incident_id=incident_id, description=hyp.description, confidence=confidence)
        for evidence_id in supporting_ids:
            hypotheses.link_evidence(row.id, evidence_id, EvidenceRelationship.SUPPORTING)
        for evidence_id in contradicting_ids:
            hypotheses.link_evidence(row.id, evidence_id, EvidenceRelationship.CONTRADICTING)

        persisted.append(
            RCAHypothesis(
                hypothesis_id=row.id,
                description=hyp.description,
                confidence=confidence,
                reasoning_summary=hyp.reasoning_summary,
                assumptions=hyp.assumptions,
                supporting_evidence_ids=supporting_ids,
                contradicting_evidence_ids=contradicting_ids,
            )
        )

    agent_executions.mark_succeeded(execution.id)

    # Deterministic, application-owned overall confidence: the model's own
    # self-reported RCAResultContent.overall_confidence is informational
    # only (persisted in the ToolCall audit trail above, never trusted as
    # authoritative) -- the value the graph actually routes on is derived
    # here from the hypotheses' own individually-validated confidences.
    # See docs/DECISIONS.md ADR-024.
    overall_confidence = max((h.confidence for h in persisted), default=0.0)

    return RCAOutcome(
        execution_id=execution.id,
        hypotheses=persisted,
        overall_confidence=overall_confidence,
        disagreement=response.data.disagreement,
        unresolved_questions=response.data.unresolved_questions,
    )
