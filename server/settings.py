"""What people can adjust in the interface: how answers are made, and how much guests may use."""

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field

from HedgeDoc.configs.app_config import config


class Tuning(BaseModel):
    """Retrieval and generation settings. Everyone has their own; they are sent along with each question."""
    temperature: float = Field(ge=0, le=1)
    top_p: float = Field(ge=0.1, le=1)
    max_tokens: int = Field(ge=256, le=2048)
    top_k: int = Field(ge=1, le=10)
    coarse_k: int = Field(ge=10, le=60)
    semantic_share: float = Field(ge=0, le=1)
    chunk_size: int = Field(ge=600, le=2400)
    # Longest history, in tokens, before its older part is replaced by a summary
    auto_compact: bool
    compact_at: int = Field(ge=500, le=3000)

    def for_question(self) -> Dict[str, Any]:
        return self.model_dump(exclude={"top_k", "chunk_size", "auto_compact", "compact_at"})


class Limits(BaseModel):
    """Per guest. None means no limit."""
    questions: Optional[int] = Field(ge=1, le=100_000)
    uploads: Optional[int] = Field(ge=1, le=10_000)
    storage_mb: Optional[int] = Field(ge=0, le=1_000_000)


def default_tuning() -> Tuning:
    return Tuning(
        temperature=min(config.LLM_TEMPERATURE or 0.0, 1.0),
        top_p=0.9,
        max_tokens=1024,
        top_k=min(max(config.TOP_K_RETRIEVAL, 1), 10),
        coarse_k=12,
        semantic_share=0.625,  # the engine's own weights, 0.5 to 0.3
        chunk_size=1200,
        auto_compact=True,
        compact_at=1500,
    )


def default_limits() -> Limits:
    # Not checked against the ranges above: .env may say anything
    return Limits.model_construct(
        questions=config.DAILY_QUESTIONS, uploads=config.DAILY_UPLOADS, storage_mb=config.USER_STORAGE_MB
    )
