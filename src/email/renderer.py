from __future__ import annotations

from datetime import datetime, UTC
from pathlib import Path
from typing import Dict

from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.core.settings.settings import settings

TEMPLATE_DIR = Path(__file__).parent / "templates"

env = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    autoescape=select_autoescape(["html", "xml"]),
)


def render_template(template_name: str, context: Dict) -> str:
    base_context = {
        "year": datetime.now(UTC).year,
        "company_name": settings.company_name,
    }

    template = env.get_template(template_name)
    return template.render(**base_context, **context)
