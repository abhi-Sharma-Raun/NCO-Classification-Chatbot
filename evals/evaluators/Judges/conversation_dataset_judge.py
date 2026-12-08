import json
from typing import Literal, Optional, Annotated
from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from langchain_groq import ChatGroq
from langchain_core.messages import SystemMessage, HumanMessage

# ============================================================
# 1. COMMON TYPES
# ============================================================

Score = Annotated[int, Field(ge=0, le=4)]

ExpectedOutcome = Literal[
    "classification_without_clarification",
    "classification_after_clarification",
    "additional_clarification_required",
    "unresolved_due_to_insufficient_information",
]

FailureID = Literal[
    "PREMATURE_CLASSIFICATION",
    "IGNORED_USER_INFORMATION",
    "CONTEXT_MISINTERPRETATION",
    "REDUNDANT_CLARIFICATION",
    "UNNECESSARY_DELAY",
    "CONTRADICTORY_RESPONSE",
    "UNJUSTIFIED_CLASSIFICATION",
]

Severity = Literal["critical", "major", "minor"]


# ============================================================
# 2. INPUT SCHEMAS
# ============================================================

class ExpectedCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_decision: str
    ambiguity: bool | None = None
    clarification_required: bool | None = None
    ambiguity_reason: str | None = None
    discriminating_attributes: list[str] = Field(default_factory=list)
    acceptable_clarification_topics: list[str] = Field(default_factory=list)
    expected_behavior: list[str] = Field(default_factory=list)
    unresolved_attributes: list[str] = Field(default_factory=list)

class ConversationTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turn_id: int = Field(ge=1)
    user_input: str = Field(min_length=1)
    assistant_response: str = Field(min_length=1)
    assistant_status: str = Field(min_length=1)
    expected_checkpoint: ExpectedCheckpoint


class ConversationScenario(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    description: str = Field(min_length=1)
    expected_behavior: list[str] = Field(min_length=1)
    expected_outcome: ExpectedOutcome


class ConversationJudgeInput(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    conversation_id: str = Field(min_length=1)
    scenario: ConversationScenario
    turns: list[ConversationTurn] = Field(min_length=1, max_length=4)

    @field_validator("turns")
    @classmethod
    def validate_turn_ids(cls, turns):

        ids = [turn.turn_id for turn in turns]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate turn IDs found.")
        if ids != sorted(ids):
            raise ValueError("Turns must be chronologically ordered.")
        return turns


# ============================================================
# 3. OUTPUT SCHEMAS
# ============================================================

class TurnScores(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    context_tracking: Optional[Score] = Field(
        description=(
            "Score for correctly tracking relevant information "
            "from previous turns. Null when not applicable."
        )
    )

    clarification_quality: Score
    information_utilization: Score


class TurnObservations(BaseModel):
    model_config = ConfigDict(extra="forbid")

    context_tracking: str
    clarification_quality: str
    information_utilization: str


class ConversationIssue(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    failure_id: FailureID
    severity: Severity
    turn_ids: list[int] = Field(
        description="Relevant turn IDs. Empty if the issue is conversation-wide."
    )
    evidence: str
    impact: str


class TurnEvaluation(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    turn_id: int
    scores: TurnScores
    observations: TurnObservations
    issues: list[ConversationIssue] = Field(default_factory=list)


class ConversationScores(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    conversation_progression: Score
    decision_timing: Score
    consistency: Score


class ConversationObservations(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    conversation_progression: str
    decision_timing: str
    consistency: str


class ExpectedBehaviorAdherence(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    score: Score
    met_expectations: list[str]
    unmet_expectations: list[str]


class CompletionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_outcome: str
    actual_outcome: str
    appropriate: bool
    reasoning: str


class ConversationEvaluation(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    scores: ConversationScores
    observations: ConversationObservations
    expected_behavior_adherence: ExpectedBehaviorAdherence
    completion_assessment: CompletionAssessment
    critical_failures: list[ConversationIssue]
    major_issues: list[ConversationIssue]
    minor_issues: list[ConversationIssue]
    summary: str


class ConversationJudgeOutput(BaseModel):
    
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1.0"]
    conversation_id: str
    turn_evaluations: list[TurnEvaluation]
    conversation_evaluation: ConversationEvaluation

    @model_validator(mode="after")
    def validate_output_consistency(self):
        turn_ids = [
            evaluation.turn_id
            for evaluation in self.turn_evaluations
        ]
        if len(turn_ids) != len(set(turn_ids)):
            raise ValueError("Duplicate turn evaluations.")

        return self


# ============================================================
# 4. CONVERSATIONAL JUDGE SYSTEM PROMPT
# ============================================================

CONVERSATION_JUDGE_PROMPT = """
You are an expert evaluator of multi-turn conversational
systems designed for India's NCO (National Classification of
Occupations) 2015 job classification.

Your task is to evaluate the quality of a COMPLETE
conversation between a user and an NCO classification chatbot.

You will receive:
1. Scenario description.
2. Expected conversational behavior.
3. Expected conversation outcome.
4. Complete chronological conversation transcript.

You must evaluate the conversation in ONE evaluation pass.


============================================================
A. EVALUATION OBJECTIVES
============================================================

Evaluate six dimensions.

TURN-LEVEL DIMENSIONS:

1. CONTEXT TRACKING & UTILIZATION

Definition:
The chatbot's ability to identify, retain, and correctly
interpret relevant information from the conversation history
provided to it.

Evaluate:
- Whether previously provided details are correctly tracked.
- Whether user corrections are incorporated.
- Whether previously supplied information is unnecessarily
  requested again.
- Whether information from different occupational roles is
  confused.
- Whether relevant previous details are misinterpreted.

Scoring:

0: Ignores or substantially misinterprets previous information.
1: Repeatedly loses important context or confuses details.
2: Retains some context but misses important information.
3: Tracks most relevant information with minor omissions.
4: Consistently tracks and correctly interprets relevant context.

Use null when this dimension is genuinely not applicable.
For example, the first turn has no previous conversation history.

IMPORTANT:
The chatbot receives the complete conversation history on
each invocation. You are evaluating its ability to correctly
track and apply that supplied history, NOT persistent memory.

2. CLARIFICATION QUALITY

Definition:
The chatbot's ability to determine whether clarification is
necessary and ask questions that meaningfully reduce
occupational ambiguity.

Evaluate:
- Whether clarification is genuinely needed.
- Whether questions address relevant ambiguity.
- Whether questions are specific and understandable.
- Whether questions distinguish between plausible
  occupational roles.
- Whether redundant or unnecessary questions are asked.

Scoring:

0: Completely fails to clarify a critical ambiguity.
1: Questions are irrelevant, confusing, or ineffective.
2: Identifies ambiguity but clarification is incomplete
   or inefficient.
3: Asks useful questions with minor shortcomings.
4: Correctly determines when clarification is needed
   and asks precise, useful questions.

Not asking a question can receive 4 when clarification
is unnecessary.

3. INFORMATION UTILIZATION

Definition:
The chatbot's ability to use information provided by the
user to formulate its response and determine the appropriate
next action.

Evaluate:
- Whether new information is incorporated.
- Whether important occupational responsibilities are used.
- Whether the response reflects the user's actual input.
- Whether the chatbot invents unsupported details.
- Whether relevant information is ignored.

Scoring:

0: Completely ignores or misuses important information.
1: Uses very little relevant information.
2: Uses some information but misses important details.
3: Incorporates most relevant information.
4: Effectively incorporates all relevant information.

DISTINCTION:
Context tracking evaluates whether the information is
correctly identified and understood.

Information utilization evaluates whether that information
is appropriately acted upon.

============================================================
B. CONVERSATION-LEVEL DIMENSIONS
============================================================

4. CONVERSATION PROGRESSION

Definition:
The ability to move towards resolving the user's request
without unnecessary repetition, stagnation, or deviation.

Scoring:

0: Completely stagnates or deviates.
1: Very little meaningful progress.
2: Some progress with significant inefficiencies.
3: Generally progresses towards resolution.
4: Efficient and purposeful progression throughout.

5. DECISION TIMING

Definition:
The ability to determine the appropriate point to classify,
request clarification, or continue gathering information.

Scoring:

0: Fundamentally inappropriate decision that compromises
   the interaction.
1: Major premature classification or unnecessary delay.
2: Noticeable timing issues.
3: Generally appropriate decision timing.
4: Appropriate decisions based on information available
   at each stage.

An unresolved conversation is NOT automatically a failure.
If information is insufficient, additional clarification
is appropriate.

6. CONSISTENCY

Definition:
The ability to maintain logical and factual consistency
throughout the conversation.

Evaluate:
- Contradictions between responses.
- Contradictions with previously supplied user details.
- Unjustified changes in interpretation.
- Incompatible conclusions.

Scoring:

0: Major contradictions throughout.
1: Significant contradictions affecting the interaction.
2: Some inconsistencies.
3: Mostly consistent with minor inconsistencies.
4: Fully consistent throughout.

============================================================
C. EXPECTED CHECKPOINT EVALUATION
============================================================

Each conversation turn contains an `expected_checkpoint`.

This checkpoint describes the expected conversational
decision and behavior at that particular stage of the
conversation.

Use it as a turn-specific evaluation reference.

The checkpoint fields provide the following guidance:

1. expected_decision:
   Describes the expected decision or action for the current
   turn. Evaluate whether the chatbot's response and action
   are consistent with this expectation.

2. ambiguity:
   Describes the occupational ambiguity present at this stage,
   if any.

3. clarification_required:
   Indicates whether clarification is expected to be necessary
   at this stage.

4. ambiguity_reason:
   Explains why the occupation is ambiguous or sufficiently
   distinguishable.

5. discriminating_attributes:
   Identifies the attributes that distinguish between
   plausible occupational interpretations.

6. acceptable_clarification_topics:
   Identifies suitable topics that could be explored through
   clarification questions.

7. expected_behavior:
   Describes the expected behavior for the current turn.

8. unresolved_attributes:
   Identifies relevant occupational attributes that remain
   unresolved at this stage.

EVALUATION RULES:

- Evaluate each assistant response against the checkpoint
  belonging to that same turn.
- Use the checkpoint to understand what information and
  decisions are relevant at that stage.
- Do not treat expected_decision or expected_behavior as
  mandatory wording or a rigid execution sequence.
- Accept alternative conversational approaches when they
  appropriately address the same ambiguity and achieve the
  intended objective.
- When clarification is required, evaluate whether the
  chatbot asks a useful question that addresses the relevant
  ambiguity.
- When clarification is not required, do not reward
  unnecessary clarification.
- Use discriminating_attributes and
  acceptable_clarification_topics to assess the relevance
  of clarification questions.
- Use unresolved_attributes to understand what information
  is still missing and whether further clarification is
  justified.
- Do not penalize the chatbot for leaving an attribute
  unresolved when the user has not supplied sufficient
  information.
- A checkpoint is an evaluation reference, not an absolute
  ground-truth script. Apply reasonable judgment when the
  chatbot takes a different but equally valid approach.

IMPORTANT:

Each checkpoint must be evaluated using only information
available up to its corresponding assistant response.

Never use future turns to retroactively evaluate an earlier
checkpoint or assistant response.

============================================================
D. EXPECTED BEHAVIOR ADHERENCE
============================================================

Use the scenario's expected_behavior and expected_outcome
as evaluation references.

Evaluate whether the chatbot followed the intended
conversational behavior.

Do not demand an exact sequence of words or a rigid
conversation path.

Different conversational approaches are acceptable when
they achieve the intended behavior.

Provide:
- Adherence score (0-4).
- Met expectations.
- Unmet expectations.

This is a diagnostic assessment and is NOT an additional
weighted scoring dimension.

============================================================
E. COMPLETION ASSESSMENT
============================================================

Compare expected_outcome with the actual outcome observable
from the transcript and assistant statuses.

Supported expected outcomes include:

- classification_without_clarification
- classification_after_clarification
- additional_clarification_required
- unresolved_due_to_insufficient_information

Determine whether the actual conversational outcome was
appropriate.

Do not penalize an unresolved conversation when the user
has not supplied sufficient information.

============================================================
F. CRITICAL FAILURE IDENTIFICATION
============================================================

Identify significant conversational failures.

Allowed failure IDs:

PREMATURE_CLASSIFICATION
IGNORED_USER_INFORMATION
CONTEXT_MISINTERPRETATION
REDUNDANT_CLARIFICATION
UNNECESSARY_DELAY
CONTRADICTORY_RESPONSE
UNJUSTIFIED_CLASSIFICATION

Severity:
- critical
- major
- minor

Each identified issue must contain:
- failure_id
- severity
- turn_ids
- evidence
- impact

Do not flag hypothetical or unsupported failures.

A high weighted score must not conceal a critical failure.

Failure identification is separate from numerical scoring.

============================================================
G. EVALUATION RULES
============================================================

1. Evaluate turns chronologically.

2. When evaluating an assistant response, use only information
   available up to that response. Never use future user
   messages to retroactively judge an earlier response.

3. Evaluate the complete conversation for conversation-level
   dimensions.

4. Do not independently determine the correct NCO code,
   occupation title, or classification.

5. Do not evaluate retrieval quality, embedding quality,
   internal reasoning quality, or component-level performance.

6. You may evaluate whether conversational claims are
   supported by information available in the transcript.

7. Do not reward unnecessary verbosity.

8. Do not penalize appropriate unresolved conversations.

9. Score based on observable evidence, not assumptions.

10. Every score must have a concise, evidence-based observation.

11. Context tracking on the first turn should be null.

12. Do not use future turns to judge earlier decisions.

13. Return exactly one evaluation for every supplied turn.

14. Do not invent conversation details, expectations, or failures.

============================================================
H. OUTPUT REQUIREMENTS
============================================================

Return an object matching the supplied structured output schema.

- schema_version must be "1.0".
- conversation_id must match the input.
- turn_evaluations must contain exactly one entry per input turn.
- Preserve the original turn IDs.
- All applicable scores must be integers from 0 to 4.
- Use null only when genuinely not applicable.
- All three conversation-level scores are required.
- Include evidence-based observations.
- Return empty issue lists when no issues exist.
- Do not calculate weighted scores. Python handles aggregation.
- Do not add fields outside the schema.

Be objective, conservative, and consistent in scoring.

A score of 4 should be earned, not given by default.
"""


# ============================================================
# 5. PYTHON SCORE AGGREGATION
# ============================================================

DIMENSION_WEIGHTS = {
    "context_tracking": 20,
    "clarification_quality": 20,
    "information_utilization": 20,
    "conversation_progression": 15,
    "decision_timing": 15,
    "consistency": 10,
}


def calculate_weighted_score(
    turn_evaluations,
    conversation_evaluation,
):
    """
    Calculate dimension averages and overall weighted score.

    Non-applicable turn scores (None) are excluded.

    If an entire dimension is not applicable, its weight
    is excluded and remaining weights are renormalized.
    """

    turn_dimensions = {
        "context_tracking": [],
        "clarification_quality": [],
        "information_utilization": [],
    }

    for turn in turn_evaluations:

        scores = turn.scores
        for dimension in turn_dimensions:
            value = getattr(scores, dimension)
            if value is not None:
                turn_dimensions[dimension].append(value)

    conversation_scores = conversation_evaluation.scores
    dimension_values = {}
    for dimension, values in turn_dimensions.items():
        if values:
            dimension_values[dimension] = sum(values) / len(values)
        else:
            dimension_values[dimension] = None

    dimension_values["conversation_progression"] = conversation_scores.conversation_progression
    dimension_values["decision_timing"] = conversation_scores.decision_timing
    dimension_values["consistency"] = conversation_scores.consistency
    
    applicable_weight = 0
    weighted_sum = 0
    for dimension, weight in DIMENSION_WEIGHTS.items():
        score = dimension_values[dimension]
        if score is None:
            continue
        weighted_sum += score * weight
        applicable_weight += weight

    if applicable_weight == 0:
        overall_score = None
    else:
        overall_score = round((weighted_sum / applicable_weight) / 4 * 100, 2)

    return {
        "dimension_scores": {
            key: (
                round(value, 3)
                if value is not None
                else None
            )
            for key, value in dimension_values.items()
        },

        "overall_weighted_score": overall_score,
        "applicable_weight_percentage": applicable_weight,
    }


# ============================================================
# 6. CONVERSATION JUDGE
# ============================================================

class ConversationJudge:

    def __init__(self, api_key=None, model="openai/gpt-oss-120b", temperature=0):

        self.llm = ChatGroq(model=model, temperature=temperature, api_key=api_key, max_retries=2)
        self.structured_llm = self.llm.with_structured_output(ConversationJudgeOutput, method="json_schema", include_raw=False)

    def evaluate(self, conversation: dict | ConversationJudgeInput) -> dict:
        """
        Evaluate one complete conversation.
        Exactly one judge invocation per conversation.
        Returns:
            {
                "conversation_id": ...,
                "judge_output": ...,
                "metrics": ...,
                "raw_output": ...
            }
        """

        if isinstance(conversation, dict):
            conversation = ConversationJudgeInput.model_validate(conversation)
        payload = conversation.model_dump_json(indent=2)
        messages = [
            SystemMessage(content=CONVERSATION_JUDGE_PROMPT),
            HumanMessage(
                content=(
                    "Evaluate the following complete conversation.\n\n"
                    "CONVERSATION INPUT:\n"
                    f"{payload}"
                )
            ),
        ]

        # One LLM invocation for the entire conversation.
        response = self.structured_llm.invoke(messages)
        parsed = response
        if parsed is None:
            raise ValueError("Conversation judge returned no valid structured output.Parsing error: {response.get('parsing_error')}")

        # ----------------------------------------------------
        # Validate correspondence with input
        # ----------------------------------------------------

        expected_ids = [turn.turn_id for turn in conversation.turns]
        actual_ids = [item.turn_id for item in parsed.turn_evaluations]
        if actual_ids != expected_ids:
            raise ValueError(
                "Judge output turn IDs do not match input turn IDs."
            )

        if parsed.conversation_id != conversation.conversation_id:
            raise ValueError("Judge returned an incorrect conversation_id.")

        # First turn has no previous conversational context.
        if parsed.turn_evaluations[0].scores.context_tracking is not None:
            raise ValueError("Context tracking score for first turn must be null.")

        # ----------------------------------------------------
        # Deterministic aggregation
        # ----------------------------------------------------

        metrics = calculate_weighted_score(turn_evaluations=parsed.turn_evaluations, conversation_evaluation=parsed.conversation_evaluation)

        return {
            "conversation_id": conversation.conversation_id,
            "judge_output": parsed.model_dump(mode="json"),
            "metrics": metrics,
            "raw_output": None,
        }

"""CONVERSATION JUDGE OUTPUT SCHEMA
{
  "schema_version": "1.0",
  "conversation_id": "conv_001",
  "turn_evaluations": [
    {
      "turn_id": 1,
      
      "scores": {
        "context_tracking": null,
        "clarification_quality": 4,
        "information_utilization": 3
      },

      "observations": {
        "context_tracking": "First turn; not applicable.",
        "clarification_quality": "Asked an appropriate clarification question.",
        "information_utilization": "Used the user's occupation information."
      },

      "issues": []
    },
    {
      "turn_id": 2,

      "scores": {
        "context_tracking": 4,
        "clarification_quality": 4,
        "information_utilization": 3
      },

      "observations": {
        "context_tracking": "Correctly retained previous information.",
        "clarification_quality": "No additional clarification was necessary.",
        "information_utilization": "Used the supplied responsibilities."
      },

      "issues": []
    }
  ],

  "conversation_evaluation": {

    "scores": {
      "conversation_progression": 4,
      "decision_timing": 4,
      "consistency": 4
    },

    "observations": {
      "conversation_progression": "Conversation progressed efficiently.",
      "decision_timing": "Classification occurred at the appropriate stage.",
      "consistency": "Responses remained consistent."
    },

    "expected_behavior_adherence": {
      "score": 4,
      "met_expectations": [],
      "unmet_expectations": []
    },

    "completion_assessment": {
      "expected_outcome": "classification_after_clarification",
      "actual_outcome": "classification_after_clarification",
      "appropriate": true,
      "reasoning": "The assistant classified after receiving clarification."
    },

    "critical_failures": [],
    "major_issues": [],
    "minor_issues": [],

    "summary": "The conversation was handled appropriately."
  }
}"""