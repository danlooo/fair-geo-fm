"""The Markdown templates' whitespace rules (markdown_env) and the model
READMEs they produce."""

import json
import re

import jinja2
import pytest
from conftest import REPO_ROOT
from model_config import discover_models, model_config
from model_page import markdown_env, render_readme


def render(template: str, **values) -> str:
    return markdown_env().from_string(template).render(values)


def test_line_holding_only_a_block_tag_disappears():
    template = "a\n  {% if shown %}\nb\n  {% endif %}\nc\n"
    assert render(template, shown=True) == "a\nb\nc\n"
    assert render(template, shown=False) == "a\nc\n"


def test_inline_tag_ending_a_line_keeps_the_newline_with_plus():
    template = "{% for x in items %}{{ x }}{% if not loop.last %},{% endif +%}\n{% endfor %}"
    assert render(template, items=[1, 2]) == "1,\n2\n"


def test_unknown_variable_fails():
    with pytest.raises(jinja2.UndefinedError):
        render("{{ missing }}")


MODELS = discover_models(REPO_ROOT, None)


@pytest.mark.parametrize("process_dir", MODELS, ids=lambda path: path.name)
@pytest.mark.parametrize("release", [False, True], ids=["staging", "release"])
def test_model_readme(process_dir, release):
    text, _url = render_readme(
        process_dir,
        "https://zenodo.org/records/1/files" if release else "https://example.org/main",
        "https://example.org/docs",
        release=release,
        release_version="v9.9" if release else None,
        doi="10.5281/zenodo.1" if release else None,
    )
    lines = text.splitlines()

    # The badges and the closing </div> stay on separate lines.
    assert not any("<Badge" in line and "</div>" in line for line in lines)

    # The parameter table has no gaps: its header, the separator and one row
    # per parameter.
    start = lines.index("| Name | Required | Default | Description |")
    rows = 0
    for line in lines[start:]:
        if not line.strip().startswith("|"):
            break
        rows += 1
    assert rows == 2 + len(model_config(process_dir)["parameters"])

    # Every JSON example is valid JSON.
    for block in re.findall(r"```json\n(.*?)```", text, re.S):
        json.loads(block)
