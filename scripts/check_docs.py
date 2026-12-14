"""Validate bilingual guides, local links and the fictional workspace offline."""

import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

root = Path(__file__).resolve().parent.parent
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([\w-]*)[ \t]*$")


def examples(page, text):
    """Preserve the order, language and exact contents of executable blocks."""
    blocks = []
    marker = None
    for line in text.splitlines(keepends=True):
        if marker is None:
            match = FENCE.fullmatch(line.rstrip("\r\n"))
            if match:
                marker, language = match.groups()
                body = []
        elif line.strip() == marker:
            if language in {"bash", "sh", "json", "yaml"}:
                blocks.append((language, "".join(body)))
            marker = None
        else:
            body.append(line)
    if marker:
        raise ValueError(f"Unclosed code block in {page.name}")
    return blocks


def check_pair(english):
    russian = english.with_suffix(".ru.md")
    for page in (english, russian):
        if not page.is_file():
            raise ValueError(f"Missing translation partner {page}")
    en, ru = english.read_text(), russian.read_text()
    if f"[Русский]({russian.name})" not in en or f"[English]({english.name})" not in ru:
        raise ValueError(f"Missing language switch for {english.name}")
    if examples(english, en) != examples(russian, ru):
        raise ValueError(
            f"Commands or configuration differ between translations of {english.name}"
        )


def main():
    for folder in ("docs", "firmware", "."):
        pages = {p for p in (root / folder).glob("*.md") if p.name != "AGENTS.md"}
        for original in sorted({p.with_name(p.stem.removesuffix(".ru") + ".md") for p in pages}):
            check_pair(original)
        if folder == ".":
            pages.add(root / "AGENTS.md")
        for page in pages:
            for ref in re.findall(r'\]\(([^)]+)\)|<img [^>]*src="([^"]+)"', page.read_text()):
                rel, _, anchor = (ref[0] or ref[1]).partition("#")
                if rel.startswith("https://"):
                    continue
                target = (page.parent / rel).resolve() if rel else page
                if not target.is_relative_to(root) or not target.exists():
                    raise ValueError(f"{page.name} has a missing or external local link {rel}")
                if anchor and target.suffix == ".md":
                    titles = re.findall(r"^#{1,6}\s+(.+)$", target.read_text(), re.MULTILINE)
                    slugs = {
                        re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
                        for title in titles
                    }
                    if anchor not in slugs:
                        raise ValueError(f"{page.name} links to a missing heading {rel}#{anchor}")
    ET.parse(root / "docs/assets/hero.svg")
    workspace = root / "examples/workspace"
    data = json.loads((workspace / "team.json").read_text())
    if re.search(r'"dispatch"\s*:\s*true', json.dumps(data)):
        raise ValueError("Example team cannot dispatch jobs")
    print("Guide pairs, commands, local links, SVG and sample workspace OK")


if __name__ == "__main__":
    main()
