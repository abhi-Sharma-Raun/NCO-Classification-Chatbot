from typing import Literal
from pydantic import BaseModel, Field, field_validator


class ExpanderOutputSchema(BaseModel):
    """Structured analysis of the user's job description for NCO search."""

    reasoning: str = Field(
        description="Step-by-step analysis of user skills and tasks."
    )
    division_reason: str = Field(
        description="Why it fits specific NCO Division(s) or why it is ambiguous."
    )
    title_reason: str = Field(
        default="",
        description="Why this title was chosen or why it is ambiguous. Return empty string if no query is generated.",
    )
    is_query_generated: bool = Field(
        description="True if a search query was formed, False otherwise."
    )
    query: str = Field(
        default="",
        description="Structured semantic search string. Empty string if input is too vague.",
    )
    note_for_analyzer: str = Field(
        default="",
        description="CRITICAL: If the user's input was ambiguous and you had to make a assumption to pick a Division, explain it here.If there are other possible divisions explain that.",
    )
    clarification_question: str = Field(
        default="",
        description="Question to ask the user if no query could be formed. Empty string if not needed.",
    )


class AnalyzerOutputSchema(BaseModel):
    """Final decision on the NCO occupation code."""

    thought_process: str = Field(
        description="Internal Phase 0-3 audit."
    )
    status: Literal["MATCH_FOUND", "MORE_INFO", "IMPROVED_SEARCH"] = Field(
        description="Final status of the analysis."
    )
    selected_code: list[str] = Field(
        default_factory=list,
        description="Selected NCO code(s), e.g. ['1234.5600']. Empty list if no match.",
    )
    selected_title: list[str] = Field(
        default_factory=list,
        description="Official title(s) for the selected code(s). Empty list if no match.",
    )
    confidence_score: int = Field(
        default=0,
        description="Confidence score from 0 to 10.",
    )
    system_directive: str = Field(
        description="If status is IMPROVED_SEARCH, provide the new search query. Otherwise provide a short technical reasoning summary."
    )
    user_message: str = Field(
        default="",
        description="End-user message. Empty string if IMPROVED_SEARCH; match announcement if MATCH_FOUND; clarification question if MORE_INFO."
    )

    @field_validator("selected_code", "selected_title", mode="before")
    @classmethod
    def normalize_str_or_list(cls, value: object) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()] if "," in value else [value.strip()]
        if isinstance(value, list):
            if not all(isinstance(item, str) for item in value):
                raise ValueError("All elements must be strings.")
            return [item.strip() for item in value if item.strip()]
        raise TypeError("Expected a string or list of strings.")

    @field_validator("confidence_score")
    @classmethod
    def validate_confidence_range(cls, value: int) -> int:
        if not 0 <= value <= 10:
            raise ValueError("confidence_score must be between 0 and 10.")
        return value