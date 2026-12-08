import json
from pathlib import Path
from typing import Any
from typing import Any
from langchain_core.messages import AIMessage, HumanMessage
from .Judges.conversation_dataset_judge import ConversationJudgeInput
from datetime import datetime, timezone
from uuid import uuid4


def load_jsonl_dataset(path: str | Path) -> list[dict]:
    path = Path(path)
    records = []
    with path.open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Invalid JSON on line {line_number}: {exc}"
                ) from exc

            if not isinstance(record, dict):
                raise ValueError(f"Record on line {line_number} must be a JSON object.")
            records.append(record)

    if not records:
        raise ValueError("Dataset is empty.")

    # Validate the basic structure before running the chatbot.
    for record in records:
        required = {"id", "conversation", "ground_truth"}
        missing = required - record.keys()
        if missing:
            raise ValueError(f"Record {record.get('id', '<unknown>')} is missing fields: {missing}")

    ids = [record["id"] for record in records]
    if len(ids) != len(set(ids)):
        raise ValueError("Dataset contains duplicate conversation IDs.")
    return records


def normalize_text_list(value: Any) -> list[str]:

    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    elif not isinstance(value, (list, tuple, set)):
        return []

    result = []
    seen = set()
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if text and text not in seen:
            result.append(text)
            seen.add(text)
    return result



def map_expected_outcome(ground_truth: dict) -> str:

    checkpoints = ground_truth.get("checkpoints", [])
    if not checkpoints:
        raise ValueError("Ground truth contains no checkpoints.")
    final_decision = str(
        ground_truth.get("expected_final_decision", "")
    ).strip().upper()

    if final_decision == "MATCH_FOUND":
        had_clarification = any(
            str(cp.get("expected_decision", "")).upper() == "MORE_INFO"
            for cp in checkpoints[:-1]
        )
        if had_clarification:
            return "classification_after_clarification"
        return "classification_without_clarification"
    
    if final_decision == "MORE_INFO":
        final_checkpoint = checkpoints[-1]
        insufficient_information = (
            ground_truth.get("insufficient_information", False)
            or final_checkpoint.get("insufficient_information", False)
        )
        if insufficient_information:
            return "unresolved_due_to_insufficient_information"
        return "additional_clarification_required"

    raise ValueError(
        f"Unsupported expected_final_decision: {final_decision}"
    )


def build_scenario_description(record: dict) -> str:

    category = record.get("category", "unspecified")
    variant = record.get("scenario_variant", "unspecified")
    language = record.get("language", "unspecified")
    return (
        f"This is a conversational NCO occupation-classification "
        f"scenario. Category: {category}. "
        f"Scenario variant: {variant}. "
        f"Language: {language}. "
        "Evaluate whether the assistant handles the user's occupational "
        "information appropriately across the conversation."
    )


def build_expected_behavior(ground_truth: dict) -> list[str]:

    checkpoints = ground_truth.get("checkpoints", [])
    behaviors = []

    for checkpoint in checkpoints:
        # Explicit behavior annotations take priority.
        explicit_behavior = normalize_text_list(checkpoint.get("expected_behavior"))
        behaviors.extend(explicit_behavior)
        expected_decision = str(
            checkpoint.get("expected_decision", "")
        ).upper()

        clarification_required = checkpoint.get(
            "clarification_required"
        )
        insufficient_information = (
            checkpoint.get("insufficient_information", False)
            or ground_truth.get("insufficient_information", False)
        )
        
        if expected_decision == "MORE_INFO":
            if insufficient_information:
                behaviors.append(
                    "Do not invent an occupation when the available "
                    "information is insufficient. Ask for concrete "
                    "occupational duties or other relevant details."
                )

            elif clarification_required:
                behaviors.append(
                    "Seek clarification instead of prematurely assigning "
                    "a final occupation."
                )

        elif expected_decision == "MATCH_FOUND":
            behaviors.append(
                "Use the available conversation information to provide "
                "a classification when the required occupational details "
                "are sufficiently established."
            )

    # Remove duplicates while preserving order.
    return normalize_text_list(behaviors)



def build_judge_turn(
    user_turn: dict,
    assistant_turn: dict,
    checkpoint: dict,
) -> dict:

    expected_checkpoint = {
        "expected_decision": checkpoint["expected_decision"],
        "ambiguity": checkpoint.get("ambiguity"),
        "clarification_required": checkpoint.get("clarification_required"),
        "ambiguity_reason": checkpoint.get("ambiguity_reason"),
        "discriminating_attributes": normalize_text_list(checkpoint.get("discriminating_attributes")),
        "acceptable_clarification_topics": normalize_text_list(checkpoint.get("acceptable_clarification_topics")),
        "expected_behavior": normalize_text_list(checkpoint.get("expected_behavior")),
        "unresolved_attributes": normalize_text_list(checkpoint.get("unresolved_attributes")),
    }

    return {
        "turn_id": user_turn["turn"],
        "user_input": user_turn["content"],
        "assistant_response": assistant_turn["assistant_response"],
        "assistant_status": assistant_turn["assistant_status"],
        "expected_checkpoint": expected_checkpoint,
    }



def build_judge_input(
    record: dict,
    executed_turns: list[dict],
) -> ConversationJudgeInput:

    conversation = record["conversation"]
    ground_truth = record["ground_truth"]
    checkpoints = ground_truth["checkpoints"]

    # Map checkpoints by their actual dataset turn number.
    checkpoint_map = {}

    for checkpoint in checkpoints:

        turn_id = checkpoint["after_user_turn"]

        if turn_id in checkpoint_map:
            raise ValueError(
                f"Duplicate checkpoint for turn {turn_id} "
                f"in conversation {record['id']}."
            )

        checkpoint_map[turn_id] = checkpoint

    # The fixed user script must be replayed completely.
    if len(executed_turns) != len(conversation):
        raise ValueError(
            f"Conversation {record['id']}: expected "
            f"{len(conversation)} executed turns, got "
            f"{len(executed_turns)}."
        )

    judge_turns = []

    for user_turn, assistant_turn in zip(
        conversation,
        executed_turns,
    ):

        turn_id = user_turn["turn"]

        if user_turn.get("role") != "user":
            raise ValueError(
                f"Unexpected role in conversation {record['id']}, "
                f"turn {turn_id}."
            )

        if assistant_turn["turn_id"] != turn_id:
            raise ValueError(
                f"Turn alignment mismatch in conversation "
                f"{record['id']}: dataset turn {turn_id}, "
                f"assistant turn {assistant_turn['turn_id']}."
            )

        checkpoint = checkpoint_map.get(turn_id)
        if checkpoint is None:
            raise ValueError(f"Missing expected checkpoint for turn {turn_id} in conversation {record['id']}.")

        judge_turns.append(
            build_judge_turn(user_turn=user_turn, assistant_turn=assistant_turn, checkpoint=checkpoint)
            )

    if len(checkpoint_map) != len(conversation):
        raise ValueError(f"Checkpoint count does not match conversation turn count for {record['id']}.")

    payload = {
        "conversation_id": record["id"],
        "scenario": {
            "description": build_scenario_description(record),
            "expected_behavior": build_expected_behavior(ground_truth),
            "expected_outcome": map_expected_outcome(ground_truth),
        },
        "turns": judge_turns,
    }

    # Validate against your existing judge input schema.
    return ConversationJudgeInput.model_validate(payload)



class GraphAdapter:
    """
    Adapts LangGraph outputs to a consistent conversational interface.

    Supports:
    - Ordinary graph outputs containing analyzer_response.
    - LangGraph interrupt outputs containing __interrupt__.
    - Conversation history carried between fresh graph invocations.

    Expected normalized response:
    {
        "assistant_response": str,
        "assistant_status": "MORE_INFO" | "MATCH_FOUND"
    }
    """

    def __init__(self, graph):
        self.graph = graph

    # -----------------------------------------------------
    # Helpers
    # -----------------------------------------------------

    @staticmethod
    def _get(value: Any, key: str, default=None):
        """Read a field from either a dict or an object."""

        if isinstance(value, dict):
            return value.get(key, default)
        return getattr(value, key, default)

    @staticmethod
    def _normalize_status(status: Any) -> str | None:
        """Normalize enum/string statuses."""

        if status is None:
            return None
        if hasattr(status, "value"):
            status = status.value
        return str(status).strip().upper()

    @staticmethod
    def _extract_interrupts(raw_output: Any) -> list:
        """Extract LangGraph interrupt objects."""

        if not isinstance(raw_output, dict):
            return []
        interrupts = raw_output.get("__interrupt__", [])
        if interrupts is None:
            return []
        if not isinstance(interrupts, (list, tuple)):
            interrupts = [interrupts]
        return list(interrupts)

    @classmethod
    def _extract_interrupt_message(cls, raw_output: Any) -> str | None:
        """Extract the user-facing question from an interrupt."""

        interrupts = cls._extract_interrupts(raw_output)
        if not interrupts:
            return None
        # Usually a graph interrupt contains one item.
        interrupt = interrupts[-1]
        value = cls._get(interrupt, "value", interrupt)
        if isinstance(value, str):
            return value.strip() or None

        if isinstance(value, dict):
            for key in ("user_message", "message", "question"):
                message = value.get(key)
                if isinstance(message, str) and message.strip():
                    return message.strip()

        return None

    @staticmethod
    def _extract_latest_ai_message(messages: list) -> str | None:
        """Fallback when analyzer_response is unavailable."""

        for message in reversed(messages):
            if isinstance(message, AIMessage):
                content = message.content
            elif isinstance(message, dict):
                if message.get("type") != "ai":
                    continue

                content = message.get("content")
            else:
                continue

            if isinstance(content, str) and content.strip():
                return content.strip()

        return None

    # -----------------------------------------------------
    # 1. INPUT BUILDER
    # -----------------------------------------------------

    @staticmethod
    def input_builder(state: dict | None, user_text: str) -> dict:
        """
        Construct a fresh graph input.

        The evaluation graph has no checkpointer, so the complete
        conversation history must be passed explicitly every time.
        """

        state = state or {}
        previous_messages = state.get("messages", [])
        messages = [*previous_messages, HumanMessage(content=user_text)]

        return {
            "messages": messages,

            # Reset per-invocation intermediate state.
            "expander_analysis": None,
            "retrieved_results": None,
            "analyzer_response": None,
            "improved_search": False,
            "improved_search_count": 1,
        }

    # -----------------------------------------------------
    # 2. STATE EXTRACTOR
    # -----------------------------------------------------

    @staticmethod
    def state_extractor(raw_output: Any, previous_state: dict | None = None) -> dict:
        """
        Extract the conversation state from graph output.

        Preserve previous messages if the graph output does not
        contain a messages field.
        """

        previous_state = previous_state or {}
        if not isinstance(raw_output, dict):
            raise TypeError(f"Expected graph output to be a dictionary, received {type(raw_output).__name__}.")

        messages = raw_output.get("messages", previous_state.get("messages", []))
        return {
            "messages": messages,
            "expander_analysis": raw_output.get("expander_analysis"),
            "retrieved_results": raw_output.get("retrieved_results"),
            "analyzer_response": raw_output.get("analyzer_response"),
            "improved_search": raw_output.get("improved_search", False),
            "improved_search_count": raw_output.get(
                "improved_search_count",
                1,
            ),
        }

    # -----------------------------------------------------
    # 3. RESPONSE EXTRACTOR
    # -----------------------------------------------------

    @classmethod
    def response_extractor(cls, raw_output: Any) -> dict:
        """
        Normalize ordinary graph outputs and interrupt outputs.
        """

        if not isinstance(raw_output, dict):
            raise TypeError(f"Expected graph output to be a dictionary, received {type(raw_output).__name__}.")

        # Case 1: LangGraph interrupt.
        interrupt_message = cls._extract_interrupt_message(raw_output)
        if interrupt_message is not None:
            return {
                "assistant_response": interrupt_message,
                "assistant_status": "MORE_INFO",
                "response_type": "interrupt",
            }

        # Case 2: Ordinary graph output.
        analyzer = raw_output.get("analyzer_response")
        if analyzer is None:
            raise ValueError("Graph output contains neither a usable interrupt nor analyzer_response.")
        status = cls._normalize_status(cls._get(analyzer, "status"))
        response = cls._get(analyzer, "user_message")
        if not isinstance(response, str) or not response.strip():
            raise ValueError("analyzer_response.user_message is missing or empty.")

        if status not in {"MORE_INFO", "MATCH_FOUND"}:
            raise ValueError(f"Unexpected analyzer status: {status!r}")

        return {
            "assistant_response": response.strip(),
            "assistant_status": status,
            "response_type": "normal",
        }

    # -----------------------------------------------------
    # 4. INVOKE ONE USER TURN
    # -----------------------------------------------------

    async def invoke_user_turn(
        self,
        previous_state: dict | None,
        user_text: str,
        config: dict | None = None,
    ) -> tuple[dict, dict, Any]:
        """
        Invoke the graph for one user turn.

        Returns:
            new_state:
                Updated conversation state.
            response:
                Normalized assistant response and status.
            raw_output:
                Original graph output, preserved for debugging.
        """

        previous_state = previous_state or {}
        graph_input = self.input_builder(state=previous_state, user_text=user_text)
        if config is None:
            raw_output = await self.graph.ainvoke(graph_input)
        else:
            raw_output = await self.graph.ainvoke(graph_input, config=config)

        new_state = self.state_extractor(raw_output=raw_output, previous_state=previous_state)
        response = self.response_extractor(raw_output)

        # If the graph was interrupted before a normal assistant
        # message was appended, add the interrupt question to history.
        if response["response_type"] == "interrupt":
            latest_ai_message = self._extract_latest_ai_message(new_state["messages"])
            if latest_ai_message != response["assistant_response"]:
                new_state["messages"] = [*new_state["messages"], AIMessage(content=response["assistant_response"])]
        return new_state, response, raw_output



class ConversationResultWriter:
    def __init__(self, output_dir: Path, dataset_version: str = "1.0"):
        
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.dataset_version = dataset_version
        self.run_id = f"run_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}_{uuid4().hex[:6]}"
        self.trace_path = self.output_dir / "conversation_eval_traces.jsonl"

    @staticmethod
    def serialize(obj):
        """Convert objects into JSON-serializable values."""

        if hasattr(obj, "model_dump"):
            return obj.model_dump(mode="json")

        if hasattr(obj, "dict"):
            return obj.dict()

        if isinstance(obj, Path):
            return str(obj)

        if hasattr(obj, "isoformat"):
            return obj.isoformat()

        raise TypeError(
            f"Object of type {type(obj).__name__} "
            "is not JSON serializable"
        )

    def save_conversation(self, conversation_id: str, execution: dict, evaluation: dict, status: str = "completed"):

        result = {
            "run_id": self.run_id,
            "dataset_version": self.dataset_version,
            "conversation_id": conversation_id,
            "status": status,
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
            "execution": execution,
            "evaluation": evaluation
        }

        with self.trace_path.open("a",encoding="utf-8") as file:
            file.write(
                json.dumps(result, default=self.serialize, ensure_ascii=False) + "\n"
            )

        return result
