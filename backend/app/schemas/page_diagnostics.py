from typing import Literal

from pydantic import BaseModel, Field


class PageDiagnosticEntry(BaseModel):
    """One thing a generated page reported while running in the sandbox."""

    level: Literal["error", "warn"] = "error"
    message: str = Field(max_length=4000)
    # "about:srcdoc:412" or a stack frame — whatever the browser gave us.
    source: str = Field(default="", max_length=500)


class PageDiagnosticsReport(BaseModel):
    """A batch from one frame. `target_id` is the section or dashboard id the
    content belongs to, which is what the next refine is keyed on."""

    target_id: str = Field(max_length=64)
    # Bounded so a page stuck in a render loop can't post an unbounded body;
    # the service applies its own ring-buffer cap on top of this.
    entries: list[PageDiagnosticEntry] = Field(default_factory=list, max_length=50)


class PageDiagnosticsResponse(BaseModel):
    accepted: int
