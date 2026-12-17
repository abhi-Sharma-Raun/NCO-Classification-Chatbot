import json
import os
import re
from typing import Any
from langchain_groq import ChatGroq

class GoldenDatasetEvaluator:
    """
    Hybrid evaluator for the NCO Classification Chatbot.

    Evaluates:
        1. Expander
        2. Retriever
        3. Analyzer
        4. Final classification outcome

    Deterministic:
        - Expander query-generation decision
        - Query presence/absence consistency
        - Candidate code Precision / Recall / F1
        - Exact candidate-set match
        - Analyzer decision accuracy
        - Final NCO classification accuracy
        - Source/code/title validation

    LLM-as-a-Judge:
        - Expander reasoning and query quality
        - Clarification quality
        - Analyzer reasoning quality

    Input:
        Either normalized predictions or raw graph states.

    Ground truth:
        case["ground_truth"]
    """

    def __init__(
        self,
        judge_model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        occupation_catalog: dict | None = None,
        metadata_code_keys: tuple = (
            "nco_code",
            "code",
            "nco_2015_code",
        ),
        metadata_title_keys: tuple = (
            "occupation_title",
            "title",
            "nco_title",
        ),
    ):
        self.client = ChatGroq(
            api_key=api_key or os.getenv("JUDGE_API_KEY")
        )

        self.judge_model = judge_model
        self.catalog = occupation_catalog or {}

        self.metadata_code_keys = metadata_code_keys
        self.metadata_title_keys = metadata_title_keys

    # ==================================================
    # 1. GENERAL UTILITIES
    # ==================================================

    @staticmethod
    def to_dict(value: Any) -> Any:
        """Convert Pydantic models and enums into plain Python data."""

        if value is None:
            return None

        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")

        if hasattr(value, "dict") and callable(value.dict):
            return value.dict()

        if hasattr(value, "value"):
            return value.value

        return value

    @classmethod
    def normalize_decision(cls, decision: Any) -> str | None:
        if decision is None:
            return None

        decision = cls.to_dict(decision)

        if not isinstance(decision, str):
            return None

        decision = decision.upper().strip()

        aliases = {
            "MATCH": "MATCH_FOUND",
            "MATCH_FOUND": "MATCH_FOUND",
            "MORE_INFO": "MORE_INFO",
            "IMPROVED_SEARCH": "IMPROVED_SEARCH",
        }

        return aliases.get(decision)

    @staticmethod
    def normalize_codes(values: Any) -> list[str]:
        """
        Normalize codes without changing meaningful digits
        or removing leading zeros.
        """

        if values is None:
            return []

        if isinstance(values, (str, int)):
            values = [values]

        if not isinstance(values, (list, tuple)):
            return []

        normalized = []

        for value in values:
            if value is None:
                continue

            code = str(value).strip()

            if code:
                normalized.append(code)

        # Preserve order while removing duplicates.
        return list(dict.fromkeys(normalized))

    @staticmethod
    def normalize_titles(values: Any) -> list[str]:
        if values is None:
            return []

        if isinstance(values, str):
            values = [values]

        if not isinstance(values, (list, tuple)):
            return []

        return [
            str(value).strip()
            for value in values
            if value is not None and str(value).strip()
        ]

    @staticmethod
    def safe_set(values: Any) -> set[str]:
        return set(
            GoldenDatasetEvaluator.normalize_codes(values)
        )

    @staticmethod
    def get_first(mapping: dict, keys: tuple):
        for key in keys:
            if key in mapping and mapping[key] is not None:
                return mapping[key]

        return None

    # ==================================================
    # 2. GRAPH OUTPUT ADAPTER
    # ==================================================

    def extract_retrieved_candidates(
        self,
        retrieved_results: Any,
    ) -> dict:
        """
        Extract candidate codes and titles from ChromaDB results.

        Supports the usual ChromaDB query result structure:

        {
            "ids": [[...]],
            "documents": [[...]],
            "metadatas": [[...]],
            "distances": [[...]]
        }

        Also supports already-normalized candidate lists.

        Multiple retrieval batches are flattened.
        """

        if not retrieved_results:
            return {
                "candidate_nco_codes": [],
                "candidate_occupation_titles": [],
            }

        if not isinstance(retrieved_results, list):
            retrieved_results = [retrieved_results]

        codes = []
        titles = []

        for batch in retrieved_results:

            if not isinstance(batch, dict):
                continue

            # Already normalized representation.
            if "candidate_nco_codes" in batch:
                codes.extend(
                    self.normalize_codes(
                        batch.get("candidate_nco_codes")
                    )
                )

                titles.extend(
                    self.normalize_titles(
                        batch.get("candidate_occupation_titles")
                    )
                )

                continue

            metadatas = batch.get("metadatas") or []

            # ChromaDB returns nested lists.
            if metadatas and isinstance(metadatas[0], list):
                metadatas = [
                    item
                    for group in metadatas
                    for item in group
                ]

            for metadata in metadatas:

                if not isinstance(metadata, dict):
                    continue

                code = self.get_first(
                    metadata,
                    self.metadata_code_keys,
                )

                title = self.get_first(
                    metadata,
                    self.metadata_title_keys,
                )

                if code is not None:
                    codes.append(str(code).strip())

                if title is not None:
                    titles.append(str(title).strip())

        return {
            "candidate_nco_codes": self.normalize_codes(codes),
            "candidate_occupation_titles": self.normalize_titles(
                titles
            ),
        }

    def normalize_graph_output(self, state: dict) -> dict:
        """
        Convert actual LangGraph state into the evaluator's
        normalized prediction representation.

        Also accepts an already-normalized prediction.
        """

        if not isinstance(state, dict):
            raise TypeError("Graph output must be a dictionary.")

        # Already normalized.
        if "decision" in state:
            actual = dict(state)

            actual["decision"] = self.normalize_decision(
                actual.get("decision")
            )

            actual["nco_codes"] = self.normalize_codes(
                actual.get("nco_codes")
            )

            actual["nco_titles"] = self.normalize_titles(
                actual.get("nco_titles")
            )

            actual["candidate_nco_codes"] = self.normalize_codes(
                actual.get("candidate_nco_codes")
            )

            actual["candidate_occupation_titles"] = (
                self.normalize_titles(
                    actual.get("candidate_occupation_titles")
                )
            )

            return actual

        expander = self.to_dict(
            state.get("expander_analysis")
        ) or {}

        analyzer = self.to_dict(
            state.get("analyzer_response")
        ) or {}

        retrieved = self.extract_retrieved_candidates(
            state.get("retrieved_results")
        )

        if not isinstance(expander, dict):
            expander = {}

        if not isinstance(analyzer, dict):
            analyzer = {}

        return {
            # Analyzer output
            "decision": self.normalize_decision(
                analyzer.get("status")
            ),

            "nco_codes": self.normalize_codes(
                analyzer.get("selected_code")
            ),

            "nco_titles": self.normalize_titles(
                analyzer.get("selected_title")
            ),

            "reason": analyzer.get("thought_process"),

            "confidence_score": analyzer.get(
                "confidence_score"
            ),

            "system_directive": analyzer.get(
                "system_directive"
            ),

            "clarification_question": analyzer.get(
                "user_message"
            ),

            # Expander output
            "expander_output": expander,

            # Retriever output
            **retrieved,

            # Graph execution information
            "improved_search": state.get(
                "improved_search"
            ),

            "improved_search_count": state.get(
                "improved_search_count"
            ),
        }

    # ==================================================
    # 3. METRICS
    # ==================================================

    @staticmethod
    def calculate_set_metrics(
        expected: set,
        predicted: set,
    ) -> dict:

        tp = len(expected & predicted)
        fp = len(predicted - expected)
        fn = len(expected - predicted)

        precision = (
            tp / (tp + fp)
            if tp + fp
            else (1.0 if not expected else 0.0)
        )

        recall = (
            tp / (tp + fn)
            if tp + fn
            else 1.0
        )

        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )

        return {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "true_positive": tp,
            "false_positive": fp,
            "false_negative": fn,
            "exact_match": expected == predicted,
        }

    # ==================================================
    # 4. EXPANDER EVALUATION
    # ==================================================

    def evaluate_expander_deterministic(
        self,
        case: dict,
        actual: dict,
    ) -> dict:

        gt = case["ground_truth"]
        expander = actual.get("expander_output") or {}

        if not isinstance(expander, dict) or not expander:
            return {
                "available": False,
                "error": "Expander output unavailable.",
            }

        predicted_flag = expander.get(
            "is_query_generated"
        )

        predicted_query = expander.get("query")

        # Only evaluate expected behavior when the dataset
        # explicitly provides this field.
        expected_flag = gt.get(
            "expected_is_query_generated"
        )

        flag_correct = None

        if expected_flag is not None:
            flag_correct = (
                isinstance(predicted_flag, bool)
                and predicted_flag == expected_flag
            )

        query_consistent = None

        if isinstance(predicted_flag, bool):
            query_exists = (
                isinstance(predicted_query, str)
                and bool(predicted_query.strip())
            )

            query_consistent = (
                query_exists if predicted_flag else not query_exists
            )

        return {
            "available": True,
            "expected_query_generated": expected_flag,
            "predicted_query_generated": predicted_flag,
            "query_generation_correct": flag_correct,
            "query_presence_consistent": query_consistent,
            "query": predicted_query,
        }

    # ==================================================
    # 5. RETRIEVER EVALUATION
    # ==================================================

    def evaluate_retriever(
        self,
        case: dict,
        actual: dict,
    ) -> dict:

        gt = case["ground_truth"]

        expected = gt.get("candidate_nco_codes")

        if expected is None:
            return {
                "available": False,
                "reason": "Expected candidate codes not provided.",
            }

        expected_codes = self.safe_set(expected)

        predicted_codes = self.safe_set(
            actual.get("candidate_nco_codes")
        )

        return {
            "available": True,
            "candidate_codes": self.calculate_set_metrics(
                expected_codes,
                predicted_codes,
            ),
        }

    # ==================================================
    # 6. SOURCE VALIDATION
    # ==================================================

    def validate_source(self, actual: dict) -> dict:

        candidates = self.normalize_codes(
            actual.get("candidate_nco_codes")
        )

        final_codes = self.normalize_codes(
            actual.get("nco_codes")
        )

        candidate_titles = self.normalize_titles(
            actual.get("candidate_occupation_titles")
        )

        final_titles = self.normalize_titles(
            actual.get("nco_titles")
        )

        if not self.catalog:
            return {
                "available": False,
                "reason": "Occupation catalog not supplied.",
                "invalid_codes": [],
                "title_mismatches": [],
            }

        invalid_codes = []
        title_mismatches = []
        length_mismatches = []

        for code in set(candidates + final_codes):
            if code not in self.catalog:
                invalid_codes.append(code)

        def validate_pairs(codes, titles, field):

            if len(codes) != len(titles):
                length_mismatches.append({
                    "field": field,
                    "codes_count": len(codes),
                    "titles_count": len(titles),
                })

            for code, title in zip(codes, titles):

                official_title = self.catalog.get(code)

                if official_title is None:
                    continue

                if title.strip().casefold() != (
                    str(official_title).strip().casefold()
                ):
                    title_mismatches.append({
                        "field": field,
                        "code": code,
                        "predicted_title": title,
                        "official_title": official_title,
                    })

        validate_pairs(
            candidates,
            candidate_titles,
            "candidates",
        )

        validate_pairs(
            final_codes,
            final_titles,
            "final_classification",
        )

        return {
            "available": True,
            "invalid_codes": invalid_codes,
            "all_codes_valid": not invalid_codes,
            "title_mismatches": title_mismatches,
            "all_titles_consistent": not title_mismatches,
            "code_title_length_mismatches": length_mismatches,
        }

    # ==================================================
    # 7. ANALYZER / OUTCOME DETERMINISTIC EVALUATION
    # ==================================================

    def evaluate_outcome_deterministic(
        self,
        case: dict,
        actual: dict,
    ) -> dict:

        gt = case["ground_truth"]

        expected_decision = self.normalize_decision(
            gt.get("expected_decision")
        )

        predicted_decision = self.normalize_decision(
            actual.get("decision")
        )

        decision_valid = predicted_decision is not None

        decision_correct = (
            expected_decision is not None
            and predicted_decision is not None
            and expected_decision == predicted_decision
        )

        final_metrics = None

        # Final classification is evaluated only when
        # a final classification is expected.
        if expected_decision == "MATCH_FOUND":

            expected_final = self.safe_set(
                gt.get("nco_codes")
            )

            predicted_final = self.safe_set(
                actual.get("nco_codes")
            )

            final_metrics = self.calculate_set_metrics(
                expected_final,
                predicted_final,
            )

        return {
            "decision": {
                "expected": expected_decision,
                "predicted": predicted_decision,
                "valid": decision_valid,
                "correct": decision_correct,
            },
            "final_classification": final_metrics,
        }

    # ==================================================
    # 8. LLM JUDGE
    # ==================================================

    def evaluate_semantic(
        self,
        case: dict,
        actual: dict,
    ) -> dict:

        gt = case["ground_truth"]

        expander = actual.get("expander_output") or {}

        expected_candidates = [
            {
                "code": code,
                "title": title,
            }
            for code, title in zip(
                gt.get("candidate_nco_codes", []),
                gt.get("candidate_occupation_titles", []),
            )
        ]

        predicted_candidates = [
            {
                "code": code,
                "title": title,
            }
            for code, title in zip(
                actual.get("candidate_nco_codes", []),
                actual.get("candidate_occupation_titles", []),
            )
        ]

        judge_input = {
            "user_query": case.get(
                "input", {}
            ).get("job_description"),

            "ground_truth": {
                "expected_decision": gt.get(
                    "expected_decision"
                ),
                "expected_is_query_generated": gt.get(
                    "expected_is_query_generated"
                ),
                "expected_candidates": expected_candidates,
                "expected_final_codes": gt.get("nco_codes", []),
                "ambiguity_reason": gt.get(
                    "ambiguity_reason"
                ),
                "discriminating_attributes": gt.get(
                    "discriminating_attributes", []
                ),
                "acceptable_clarification_topics": gt.get(
                    "acceptable_clarification_topics", []
                ),
            },

            "predicted": {
                "expander": expander,
                "decision": actual.get("decision"),
                "candidate_occupations": predicted_candidates,
                "final_codes": actual.get("nco_codes", []),
                "final_titles": actual.get("nco_titles", []),
                "reasoning": actual.get("reason"),
                "clarification_question": actual.get(
                    "clarification_question"
                ),
            },
        }

        clarification_applicable = (
            self.normalize_decision(
                gt.get("expected_decision")
            ) == "MORE_INFO"
        )

        system_prompt = """
You are an expert evaluator for an Indian National
Classification of Occupations (NCO) chatbot.

Evaluate the predicted output against the supplied ground truth.

Do not assume the ground truth is correct about facts that
are contradicted by the supplied input or occupation catalog.
Do not invent occupational facts or NCO codes.

GENERAL RULES:

1. Do not demand exact wording.
2. Accept semantically equivalent explanations and questions.
3. Do not reward unsupported assumptions.
4. Evaluate decisions using the original user query.
5. Do not penalize a valid alternative reasoning approach.
6. Distinguish candidate retrieval from final classification.
7. A correct candidate set does not automatically mean
   the final classification is correct.
8. An IMPROVED_SEARCH decision is an intermediate action,
   not a final classification.
9. Do not assume that a query is good merely because it
   contains occupation titles.
10. Evaluate whether the Expander preserves ambiguity
    rather than prematurely assuming a division or occupation.

SCORING:

EXPANDER:
- reasoning_quality: 0-4
- query_quality: 0-4
- ambiguity_handling: 0-4
- unsupported_assumptions: 0-4

CLARIFICATION:
- relevance: 0-4
- discriminative_power: 0-4
- neutrality: 0-4
- clarity: 0-4

ANALYZER:
- information_assessment: 0-4
- distinction_identification: 0-4
- unsupported_assumptions: 0-4
- decision_consistency: 0-4

For unsupported_assumptions:
4 means no unsupported assumptions.
0 means serious unsupported assumptions.

For all other dimensions:
4 means excellent.
0 means completely incorrect or absent.

Use null when a dimension cannot reasonably be evaluated.

Return ONLY valid JSON with this structure:

{
  "expander": {
    "reasoning_quality": null,
    "query_quality": null,
    "ambiguity_handling": null,
    "unsupported_assumptions": null,
    "feedback": ""
  },
  "clarification": {
    "relevance": null,
    "discriminative_power": null,
    "neutrality": null,
    "clarity": null,
    "feedback": ""
  },
  "analyzer": {
    "information_assessment": null,
    "distinction_identification": null,
    "unsupported_assumptions": null,
    "decision_consistency": null,
    "feedback": ""
  },
  "major_errors": [],
  "minor_errors": []
}
"""

        response = self.client.chat.completions.create(
            model=self.judge_model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        judge_input,
                        ensure_ascii=False,
                    ),
                },
            ],
        )

        content = response.choices[0].message.content

        if not content:
            raise ValueError("LLM judge returned empty content.")

        result = json.loads(content)

        score_fields = {
            "expander": [
                "reasoning_quality",
                "query_quality",
                "ambiguity_handling",
                "unsupported_assumptions",
            ],
            "clarification": [
                "relevance",
                "discriminative_power",
                "neutrality",
                "clarity",
            ],
            "analyzer": [
                "information_assessment",
                "distinction_identification",
                "unsupported_assumptions",
                "decision_consistency",
            ],
        }

        for section, fields in score_fields.items():

            section_result = result.get(section)

            if not isinstance(section_result, dict):
                raise ValueError(
                    f"Judge response missing section: {section}"
                )

            scores = []

            for field in fields:

                score = section_result.get(field)

                if score is not None:
                    if (
                        isinstance(score, bool)
                        or not isinstance(score, int)
                        or not 0 <= score <= 4
                    ):
                        raise ValueError(
                            f"Invalid judge score: {section}.{field}"
                        )

                    scores.append(score)

            # Clarification is applicable only when
            # additional information is expected.
            if (
                section == "clarification"
                and not clarification_applicable
            ):
                for field in fields:
                    section_result[field] = None

                scores = []

            section_result["total"] = (
                sum(scores)
                if len(scores) == 4
                else None
            )

        for key in ("major_errors", "minor_errors"):
            if not isinstance(result.get(key), list):
                raise ValueError(
                    f"Judge response field {key} must be a list."
                )

        return result

    # ==================================================
    # 9. COMPLETE CASE EVALUATION
    # ==================================================

    def evaluate_case(
        self,
        case: dict,
        actual: dict,
        use_llm_judge: bool = True,
    ) -> dict:

        actual = self.normalize_graph_output(actual)

        expander_metrics = (
            self.evaluate_expander_deterministic(
                case,
                actual,
            )
        )

        retriever_metrics = self.evaluate_retriever(
            case,
            actual,
        )

        outcome_metrics = (
            self.evaluate_outcome_deterministic(
                case,
                actual,
            )
        )

        source_validation = self.validate_source(
            actual
        )

        semantic = None
        judge_error = None

        if use_llm_judge:
            try:
                semantic = self.evaluate_semantic(
                    case,
                    actual,
                )
            except Exception as error:
                judge_error = str(error)

        return {
            "id": case["id"],
            "category": case.get("category"),
            "deterministic": {
                "expander": expander_metrics,
                "retriever": retriever_metrics,
                "outcome": outcome_metrics,
                "source_validation": source_validation,
            },
            "semantic": semantic,
            "judge_error": judge_error,
        }

    # ==================================================
    # 10. DATASET EVALUATION
    # ==================================================

    def evaluate_dataset(
        self,
        test_cases: list,
        predictions: dict,
        use_llm_judge: bool = True,
    ) -> list:

        results = []

        for case in test_cases:

            case_id = case["id"]

            if case_id not in predictions:
                results.append({
                    "id": case_id,
                    "category": case.get("category"),
                    "error": "Prediction missing.",
                })
                continue

            try:
                result = self.evaluate_case(
                    case,
                    predictions[case_id],
                    use_llm_judge=use_llm_judge,
                )

            except Exception as error:
                result = {
                    "id": case_id,
                    "category": case.get("category"),
                    "error": str(error),
                }

            results.append(result)

        return results


# ======================================================
# 11. SAVE RESULTS
# ======================================================

def save_results(
    results: list,
    path: str = "golden_evaluation_results.json",
):
    directory = os.path.dirname(path)

    if directory:
        os.makedirs(directory, exist_ok=True)

    with open(path, "w", encoding="utf-8") as file:
        json.dump(
            results,
            file,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
