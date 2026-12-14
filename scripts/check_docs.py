"""Validate local links and the bundled fictional workspace. No network."""

import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

root = Path(__file__).resolve().parent.parent
for folder in ("docs", "firmware", "examples", "."):
    for page in (root / folder).glob("*.md"):
        for ref in re.findall(r'\]\(([^)]+)\)|<img [^>]*src="([^"]+)"', page.read_text()):
            rel = (ref[0] or ref[1]).split("#")[0]
            if not rel or rel.startswith("https://"):
                continue
            target = (page.parent / rel).resolve()
            if not target.is_relative_to(root) or not target.exists():
                raise ValueError(f"{page.name} has a missing or external local link {rel}")
ET.parse(root / "docs/assets/hero.svg")
workspace = root / "examples/workspace"
data = json.loads((workspace / "team.json").read_text())
if re.search(r'"dispatch"\s*:\s*true', json.dumps(data)):
    raise ValueError("Example team cannot dispatch jobs")
print("Local links, SVG and sample workspace OK")
