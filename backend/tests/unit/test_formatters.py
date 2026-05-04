import pytest

from models import CodeIncrement, PatchSet
from utils.formatters import build_patch_context, format_acceptance_criteria, format_codebase


@pytest.mark.unit
@pytest.mark.unit
def test_format_codebase_empty():
    assert format_codebase({}) == "(empty — no files yet)"


@pytest.mark.unit
def test_format_codebase_markdown_fences():
    result = format_codebase({"main.py": "x = 1"})
    assert "### main.py" in result
    assert "```" in result
    assert "x = 1" in result


@pytest.mark.unit
def test_format_codebase_sorts_by_path():
    tree = {"z.py": "last", "a.py": "first"}
    result = format_codebase(tree)
    assert result.index("a.py") < result.index("z.py")


@pytest.mark.unit
def test_format_codebase_multiple_files():
    tree = {"a.py": "aaa", "b.py": "bbb"}
    result = format_codebase(tree)
    assert "a.py" in result
    assert "b.py" in result


@pytest.mark.unit
def test_format_acceptance_criteria_empty():
    assert format_acceptance_criteria([]) == ""


@pytest.mark.unit
def test_format_acceptance_criteria_prefixes_dash():
    result = format_acceptance_criteria(["Returns 200", "Has JSON body"])
    assert result == "- Returns 200\n- Has JSON body"


@pytest.mark.unit
def test_format_acceptance_criteria_single():
    result = format_acceptance_criteria(["Only one criterion"])
    assert result == "- Only one criterion"


@pytest.mark.unit
def test_build_patch_context_none():
    assert build_patch_context(None) == "No code available"


@pytest.mark.unit
def test_build_patch_context_empty_patch():
    artifact = CodeIncrement(patch=PatchSet())
    assert build_patch_context(artifact) == "No changes in patch"


@pytest.mark.unit
def test_build_patch_context_added():
    artifact = CodeIncrement(patch=PatchSet(added={"app.py": "x = 1"}))
    result = build_patch_context(artifact)
    assert "ADDED: app.py" in result
    assert "x = 1" in result


@pytest.mark.unit
def test_build_patch_context_modified():
    artifact = CodeIncrement(patch=PatchSet(modified={"app.py": "x = 2"}))
    result = build_patch_context(artifact)
    assert "MODIFIED: app.py" in result
    assert "x = 2" in result


@pytest.mark.unit
def test_build_patch_context_deleted():
    artifact = CodeIncrement(patch=PatchSet(deleted=["old.py"]))
    result = build_patch_context(artifact)
    assert "DELETED: old.py" in result


@pytest.mark.unit
def test_build_patch_context_all_types():
    artifact = CodeIncrement(
        patch=PatchSet(
            added={"new.py": "new"},
            modified={"existing.py": "updated"},
            deleted=["gone.py"],
        )
    )
    result = build_patch_context(artifact)
    assert "ADDED: new.py" in result
    assert "MODIFIED: existing.py" in result
    assert "DELETED: gone.py" in result
