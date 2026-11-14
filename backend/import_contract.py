import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool, model_validator


schema_path = Path(__file__).resolve().parents[1] / "contracts/review_response_v4.schema.json"
review_schema = Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8")))

ExternalId = Annotated[str, Field(min_length=1, max_length=255, pattern=r"\S")]
JsonObject = dict[str, JsonValue]


def has_nul(value):
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any("\x00" in key or has_nul(item) for key, item in value.items())
    if isinstance(value, list):
        return any(has_nul(item) for item in value)
    return False


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SourceFile(ContractModel):
    path: Annotated[str, Field(min_length=1, max_length=512)]
    content: str
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]

    @model_validator(mode="after")
    def check_file(self):
        path = PurePosixPath(self.path)
        if path.is_absolute() or path.as_posix() != self.path or path == PurePosixPath("."):
            raise ValueError("source path must be a normalized relative POSIX path")
        if ".." in path.parts or "\\" in self.path or ":" in self.path:
            raise ValueError("source path must be a normalized relative POSIX path")
        if hashlib.sha256(self.content.encode("utf-8")).hexdigest() != self.sha256:
            raise ValueError("source content does not match sha256")
        return self


class CodeExample(ContractModel):
    external_id: ExternalId
    source_id: ExternalId
    language: Literal["python"]
    source_files: Annotated[list[SourceFile], Field(min_length=1)]
    allowed_context: str
    metadata: JsonObject = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_file_paths(self):
        if len({file.path for file in self.source_files}) != len(self.source_files):
            raise ValueError("source file paths must be unique")
        return self


class ExperimentRun(ContractModel):
    external_id: ExternalId
    backend: ExternalId
    model_id: ExternalId | None = None
    model_revision: ExternalId | None = None
    synthetic: StrictBool
    metadata: JsonObject = Field(default_factory=dict)


class ModelReview(ContractModel):
    external_id: ExternalId
    prompt: str
    raw_response: str | None
    structured_response: JsonObject | None
    status: Literal["awaiting_experts", "measured_empty_review", "manual_extraction_required", "infrastructure_error"]
    automatic_checks: list[JsonObject] = Field(default_factory=list)
    metadata: JsonObject = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_response(self):
        if self.status == "manual_extraction_required":
            if self.raw_response is None or self.structured_response is not None:
                raise ValueError("manual extraction requires raw_response and a null structured_response")
        if self.status in ("awaiting_experts", "measured_empty_review"):
            if self.raw_response is None or self.structured_response is None:
                raise ValueError("a parsed review requires raw_response and structured_response")
        if self.structured_response is not None:
            error = next(review_schema.iter_errors(self.structured_response), None)
            if error is not None:
                path = "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.path)
                raise ValueError(f"structured_response{path} violates the review schema ({error.validator})")
            has_issues = bool(self.structured_response["issues"])
            if (self.status == "awaiting_experts" and not has_issues) or (
                self.status == "measured_empty_review" and has_issues
            ):
                raise ValueError("review status and number of issues disagree")
        return self


class ImportItem(ContractModel):
    example: CodeExample
    run: ExperimentRun
    review: ModelReview

    @model_validator(mode="after")
    def check_database_encoding(self):
        payload = self.model_dump()
        try:
            encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            encoded.encode("utf-8")
        except (UnicodeEncodeError, ValueError):
            raise ValueError("payload contains invalid Unicode or a non-finite number") from None
        if "\\u0000" in encoded and has_nul(payload):
            raise ValueError("payload contains a NUL character")
        return self


class ImportBatch(ContractModel):
    schema_version: Literal["ccrqs-import-v1"]
    items: Annotated[list[Any], Field(min_length=1, max_length=100)]


class ItemResult(ContractModel):
    index: int
    status: Literal["accepted", "already_accepted", "error"]
    external_result_id: str | None = None
    review_id: str | None = None
    publication_status: str | None = None
    error_code: str | None = None
    detail: str | None = None
