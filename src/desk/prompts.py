"""Carga de prompts versionados (prompts/*.yaml) y render de templates."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT_PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"


class PromptNotFoundError(Exception):
    """No existe un YAML de prompt con esa versión."""


@dataclass(frozen=True)
class PromptTemplate:
    id: str
    version: str
    description: str
    system: str
    user_template: str = ""


@lru_cache  # una lectura por proceso: el grafo se arma en cada consulta
def _load_all(prompts_dir: Path | None) -> dict[str, PromptTemplate]:
    templates = {}
    for path in sorted((prompts_dir or DEFAULT_PROMPTS_DIR).glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["version"] = str(data["version"])
        templates[data["version"]] = PromptTemplate(**data)
    return templates


def load_prompt(version: str, prompts_dir: Path | None = None) -> PromptTemplate:
    templates = _load_all(prompts_dir)
    if version not in templates:
        raise PromptNotFoundError(
            f"no existe el prompt {version!r}; disponibles: {', '.join(sorted(templates))}"
        )
    return templates[version]


def render(template: str, **values) -> str:
    # replace y no format: las llaves dentro de preguntas o chunks no deben romper el template.
    for name, value in values.items():
        template = template.replace("{" + name + "}", str(value))
    return template
