"""Line-addressable resume document and explicit, validated edit operations."""
from typing import List, Literal, Optional

from pydantic import BaseModel

from backend.services.scoring_engine import join_wrapped_lines
from backend.services.section_detector import classify_line

MAX_LINE_CHARS = 600


class Section(BaseModel):
    name: str                 # canonical name, or "header" for text before any heading
    heading: str = ""         # heading exactly as written
    lines: List[str] = []
    style: str = ""           # custom sections: "text", "bullets" or "records" (how lines are structured)


class ResumeDocument(BaseModel):
    sections: List[Section]

    def to_text(self) -> str:
        blocks = []
        for section in self.sections:
            body = ([section.heading] if section.heading else []) + section.lines
            if body:
                blocks.append("\n".join(body))
        return "\n\n".join(blocks)

    def scoring_text(self) -> str:
        """Text used for ATS scoring: standard sections as written, plus the content (not the titles,
        organisations or dates) of custom sections, placed under a heading the scorer understands."""
        from backend.services.optimizer.analysis_text import build
        return build(self)[0]

    def analysis_report(self) -> dict:
        from backend.services.optimizer.analysis_text import build
        return build(self)[1]

    def find(self, name: str, index: int = 0) -> Optional[Section]:
        matches = [s for s in self.sections if s.name == name]
        return matches[index] if index < len(matches) else None


def place_links(text: str, links: str) -> str:
    """Move hyperlinks the PDF extractor appended at the end into the contact header, without repeats."""
    if not links or not text.endswith(links):
        return text
    lines = text[:-len(links)].rstrip().split("\n")
    body = "\n".join(lines)
    missing = [url for url in dict.fromkeys(links.split("\n")) if url not in body]
    at = next((i for i, line in enumerate(lines) if classify_line(line.strip())[0]), len(lines))
    return "\n".join(lines[:at] + missing + lines[at:])


def parse_document(text: str) -> ResumeDocument:
    """Split text into sections without dropping any non-blank line."""
    sections = [Section(name="header")]
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        match, inline_body = classify_line(stripped)
        if match:
            heading = stripped[: len(stripped) - len(inline_body)].strip() if inline_body else stripped
            sections.append(Section(name=match[0], heading=heading,
                                    lines=[inline_body] if inline_body else []))
        else:
            sections[-1].lines.append(stripped)
    for section in sections:
        if section.name != "header":      # name and contact lines never wrap into each other
            section.lines = [line for line in join_wrapped_lines("\n".join(section.lines)) if line]
    return ResumeDocument(sections=[s for s in sections if s.lines or s.heading])


class Operation(BaseModel):
    op_id: str
    type: Literal["replace_line", "remove_line", "add_line", "add_summary"]
    section: str
    section_index: int = 0       # which occurrence, if a section repeats
    line_index: int = 0          # for add_line: insert before this position
    original: str = ""           # content the suggestion was generated from
    new_text: str = ""


class OperationError(ValueError):
    """An operation cannot be applied; nothing was changed."""


class StaleOperationError(OperationError):
    pass


def apply_operations(document: ResumeDocument, operations: List[Operation]) -> ResumeDocument:
    """Validate every operation, then return a changed copy. All or nothing."""
    ids, targets = set(), set()
    for op in operations:
        if op.op_id in ids:
            raise OperationError(f"Operation {op.op_id} was supplied twice")
        ids.add(op.op_id)
        if op.type != "remove_line":
            if not op.new_text.strip() or "\n" in op.new_text or len(op.new_text) > MAX_LINE_CHARS:
                raise OperationError(f"{op.op_id}: text must be one non-empty line of at most {MAX_LINE_CHARS} characters")
            if classify_line(op.new_text.strip())[0]:
                raise OperationError(f"{op.op_id}: text would be read as a section heading")
        if op.type == "add_summary":
            if document.find("summary"):
                raise StaleOperationError(f"{op.op_id}: a summary section already exists")
            key = ("summary", "new")
        else:
            section = document.find(op.section, op.section_index)
            if section is None:
                raise StaleOperationError(f"{op.op_id}: section '{op.section}' no longer exists")
            if op.type == "add_line":
                if not 0 <= op.line_index <= len(section.lines):
                    raise StaleOperationError(f"{op.op_id}: insert position no longer exists")
                if op.new_text.strip() in section.lines:
                    raise OperationError(f"{op.op_id}: that line is already present")
            elif not (0 <= op.line_index < len(section.lines)) or section.lines[op.line_index] != op.original:
                raise StaleOperationError(f"{op.op_id}: the original text has changed; review it again")
            key = (op.section, op.section_index, op.line_index, op.type == "add_line")
        if key in targets:
            raise OperationError(f"{op.op_id}: another change already targets the same place")
        targets.add(key)

    result = document.model_copy(deep=True)
    # Bottom-up, so earlier line numbers stay valid.
    for op in sorted((o for o in operations if o.type != "add_summary"),
                     key=lambda o: (o.line_index, o.type != "add_line"), reverse=True):
        lines = result.find(op.section, op.section_index).lines
        if op.type == "replace_line":
            lines[op.line_index] = op.new_text.strip()
        elif op.type == "remove_line":
            del lines[op.line_index]
        else:
            lines.insert(op.line_index, op.new_text.strip())
    for op in operations:
        if op.type == "add_summary":
            position = 1 if result.sections and result.sections[0].name == "header" else 0
            result.sections.insert(position, Section(name="summary", heading="Summary",
                                                     lines=[op.new_text.strip()]))
    return result
