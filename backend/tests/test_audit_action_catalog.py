"""Every audit action the backend writes is documented and labeled in UI and export."""

import ast
import json
import re
from pathlib import Path

from app.exports.audit_excel_generator import _TRANSLATIONS

BACKEND_ROOT = Path(__file__).parents[1]
REPO_ROOT = BACKEND_ROOT.parent
SECURITY_DOC = REPO_ROOT / "docs/security.md"


def _literal_arg(call: ast.Call, position: int, keyword: str) -> str:
    for kw in call.keywords:
        if kw.arg == keyword:
            node = kw.value
            break
    else:
        node = call.args[position]
    assert isinstance(node, ast.Constant) and isinstance(node.value, str), (
        f"log_action {keyword} must be a string literal (line {call.lineno})"
    )
    return node.value


def _emitted_audit_entries() -> set[tuple[str, str]]:
    """(action, entity_type) of every log_action call in app/."""
    entries = set()
    for path in (BACKEND_ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name != "log_action":
                continue
            entries.add((_literal_arg(node, 2, "action"), _literal_arg(node, 3, "entity_type")))
    return entries


def _documented_audit_entries() -> set[tuple[str, str]]:
    text = SECURITY_DOC.read_text()
    section = text.split("## Audit Log", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"^\| `([a-z_]+)` \| `([a-z_]+)` \|", section, flags=re.MULTILINE))


def _frontend_audit_labels(lang: str) -> dict:
    return json.loads((REPO_ROOT / f"frontend/src/i18n/{lang}.json").read_text())["auditLog"]


def test_emitted_actions_found():
    assert ("remediation_auto_resolved", "remediation") in _emitted_audit_entries()


def test_security_doc_lists_exactly_the_emitted_actions():
    assert _documented_audit_entries() == _emitted_audit_entries()


def test_frontend_labels_cover_emitted_actions_and_entities():
    emitted = _emitted_audit_entries()
    for lang in ("de", "en"):
        labels = _frontend_audit_labels(lang)
        assert {a for a, _ in emitted} - set(labels["actions"]) == set(), lang
        assert {e for _, e in emitted} - set(labels["entities"]) == set(), lang


def test_export_labels_cover_emitted_actions():
    actions = {a for a, _ in _emitted_audit_entries()}
    for lang in ("de", "en"):
        assert actions - set(_TRANSLATIONS[lang]["actions"]) == set(), lang
