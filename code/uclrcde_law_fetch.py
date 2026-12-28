"""Turn BC Laws' official XML into the engine's plain law text
(B32 job 3, apccs #626).

The watcher and the build both use this one converter, so the text
shipped in the app and the text a fresh download produces are made
the same way and can be compared provision by provision.

What it does: reads the official consolidation XML that BC Laws
publishes for one law (the Queen's Printer licence note is in the
file itself), walks its sections in order, and writes one block per
rule or section in the shape the rest of the engine already uses —
the heading first ("Rule 28", "Section 3"), then the provision's own
words with their subsection and paragraph numbers, "(1)", "(a)",
kept in place. Definitions and tables are provisions' words and
are kept. Marginal notes and historical (amendment) notes are not
enacted words and are left out, the same choice the locked route
extracts made. Whitespace is made single. Nothing is reworded; a
word that is in the XML is in the text, in the same order.

Inputs: the XML as bytes or text, and which law ("pcfr" or "fla").
Outputs: the plain text, and a list of provisions (number + text)
for the watcher. Errors: ValueError starting LAW_FETCH_ for XML
that does not parse or holds no sections.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

_HEADING = {"pcfr": "Rule", "fla": "Section"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _inner_text(element) -> str:
    """Every word inside an element, in document order (itertext
    keeps a child's words ahead of the text that follows it),
    whitespace single."""
    return " ".join(" ".join(element.itertext()).split())


def _num_of(element) -> str:
    """The element's own number label ('28', '3.1', 'a', 'ii')."""
    for child in element:
        if _local(child.tag) == "num":
            return " ".join((child.text or "").split())
    return ""


def _provision_body(section) -> str:
    """One section's words: subsections and paragraphs in order,
    each with its number in front, the way the printed law reads."""
    pieces = []
    for child in section:
        kind = _local(child.tag)
        if kind == "marginalnote":
            continue
        if kind == "num":
            continue
        if kind == "subsection":
            label = _num_of(child)
            sub = []
            for node in child:
                nkind = _local(node.tag)
                if nkind == "num":
                    continue
                if nkind == "text":
                    sub.append(_inner_text(node))
                elif nkind == "definition":
                    sub.append(_inner_text(node))
                elif nkind == "paragraph":
                    plabel = _num_of(node)
                    ptext = []
                    for pnode in node:
                        pkind = _local(pnode.tag)
                        if pkind == "num":
                            continue
                        if pkind == "text":
                            ptext.append(_inner_text(pnode))
                        elif pkind == "subparagraph":
                            slabel = _num_of(pnode)
                            stext = " ".join(
                                _inner_text(t) for t in pnode
                                if _local(t.tag) == "text")
                            ptext.append(f"({slabel}) {stext}" if slabel else stext)
                    joined = " ".join(p for p in ptext if p)
                    sub.append(f"({plabel}) {joined}" if plabel else joined)
            body = " ".join(p for p in sub if p)
            pieces.append(f"({label}) {body}" if label else body)
        elif kind == "text":
            pieces.append(_inner_text(child))
        elif kind in ("definition", "table"):
            pieces.append(_inner_text(child))
        elif kind == "paragraph":
            label = _num_of(child)
            body = " ".join(_inner_text(t) for t in child if _local(t.tag) == "text")
            pieces.append(f"({label}) {body}" if label else body)
    return " ".join(p for p in pieces if p)


def provisions_from_xml(xml_text, law: str) -> list[dict]:
    """The law's provisions: [{'num': '28', 'text': 'Rule 28 (1) ...'}]."""
    if law not in _HEADING:
        raise ValueError("LAW_FETCH_BAD_LAW: law is 'pcfr' or 'fla'")
    if isinstance(xml_text, str):
        xml_text = xml_text.encode("utf-8")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as error:
        raise ValueError(f"LAW_FETCH_BAD_XML: {error}") from error
    heading = _HEADING[law]
    found = []
    for element in root.iter():
        if _local(element.tag) != "section":
            continue
        num = _num_of(element)
        if not num:
            continue
        body = _provision_body(element)
        found.append({"num": num, "text": f"{heading} {num} {body}".strip()})
    if not found:
        raise ValueError("LAW_FETCH_NO_SECTIONS: no sections in the XML")
    return found


def law_text_from_xml(xml_text, law: str, header_lines: list[str]) -> str:
    """The shipped document: a header block naming the source and
    the 'current to' date, then one block per provision."""
    blocks = ["\n".join(header_lines)]
    blocks.extend(item["text"] for item in provisions_from_xml(xml_text, law))
    return "\n\n".join(blocks) + "\n"


def split_shipped_text(text: str, law: str) -> list[dict]:
    """The provisions of a shipped document, for the watcher:
    [{'num': '28', 'text': '...'}] in order, header block skipped."""
    if law not in _HEADING:
        raise ValueError("LAW_FETCH_BAD_LAW: law is 'pcfr' or 'fla'")
    pattern = re.compile(rf"^{_HEADING[law]} ([0-9]+(?:\.[0-9]+)*[A-Za-z]?|[0-9]+-[0-9]+) ")
    found = []
    for block in text.split("\n\n"):
        block = block.strip()
        match = pattern.match(block)
        if match:
            found.append({"num": match.group(1), "text": block})
    return found
