"""Optional project shelf available only through the trusted owner route."""

import re

from voice_projects import project_catalog, project_lookup


def owner_project_lookup(q):
    result = project_lookup(q, owner=True)
    if result["status"] == "unavailable" and re.search(r"\b(?:проект(?:ов|ы)|projects)\b", q, re.I):
        return project_catalog(owner=True)
    return result
