import pytest

from models import PatchSet
from utils.patches import merge_patches


@pytest.mark.unit
def test_merge_empty_prev_passes_through_new():
    new = PatchSet(added={"a.py": "x"}, modified={"b.py": "y"}, deleted=["c.py"])
    out = merge_patches(PatchSet(), new)
    assert out.added == {"a.py": "x"}
    assert out.modified == {"b.py": "y"}
    assert out.deleted == ["c.py"]


@pytest.mark.unit
def test_merge_empty_new_keeps_prev():
    prev = PatchSet(added={"a.py": "x"}, modified={"b.py": "y"}, deleted=["c.py"])
    out = merge_patches(prev, PatchSet())
    assert out.added == {"a.py": "x"}
    assert out.modified == {"b.py": "y"}
    assert out.deleted == ["c.py"]


@pytest.mark.unit
def test_merge_keeps_prior_files_when_new_only_modifies_subset():
    prev = PatchSet(added={"a.py": "1", "b.py": "2", "c.py": "3"})
    new = PatchSet(modified={"b.py": "2-updated"})
    out = merge_patches(prev, new)
    assert out.added == {"a.py": "1", "b.py": "2-updated", "c.py": "3"}
    assert out.modified == {}


@pytest.mark.unit
def test_merge_added_then_added_same_path_overwrites_content():
    prev = PatchSet(added={"a.py": "old"})
    new = PatchSet(added={"a.py": "new"})
    out = merge_patches(prev, new)
    assert out.added == {"a.py": "new"}


@pytest.mark.unit
def test_merge_added_then_modified_keeps_added_with_new_content():
    prev = PatchSet(added={"a.py": "old"})
    new = PatchSet(modified={"a.py": "new"})
    out = merge_patches(prev, new)
    assert out.added == {"a.py": "new"}
    assert out.modified == {}


@pytest.mark.unit
def test_merge_modified_then_added_keeps_modified_with_new_content():
    prev = PatchSet(modified={"a.py": "v1"})
    new = PatchSet(added={"a.py": "v2"})
    out = merge_patches(prev, new)
    assert out.modified == {"a.py": "v2"}
    assert out.added == {}


@pytest.mark.unit
def test_merge_added_then_deleted_drops_from_added():
    prev = PatchSet(added={"a.py": "x", "b.py": "y"})
    new = PatchSet(deleted=["a.py"])
    out = merge_patches(prev, new)
    assert "a.py" not in out.added
    assert out.added == {"b.py": "y"}
    assert "a.py" in out.deleted


@pytest.mark.unit
def test_merge_modified_then_deleted_drops_from_modified():
    prev = PatchSet(modified={"a.py": "x"})
    new = PatchSet(deleted=["a.py"])
    out = merge_patches(prev, new)
    assert out.modified == {}
    assert "a.py" in out.deleted


@pytest.mark.unit
def test_merge_deleted_then_added_resurrects():
    prev = PatchSet(deleted=["a.py"])
    new = PatchSet(added={"a.py": "fresh"})
    out = merge_patches(prev, new)
    assert out.added == {"a.py": "fresh"}
    assert out.deleted == []


@pytest.mark.unit
def test_merge_deleted_then_modified_resurrects():
    prev = PatchSet(deleted=["a.py"])
    new = PatchSet(modified={"a.py": "fresh"})
    out = merge_patches(prev, new)
    assert out.modified == {"a.py": "fresh"}
    assert out.deleted == []


@pytest.mark.unit
def test_merge_dedups_deleted_paths():
    prev = PatchSet(deleted=["a.py"])
    new = PatchSet(deleted=["a.py"])
    out = merge_patches(prev, new)
    assert out.deleted == ["a.py"]


@pytest.mark.unit
def test_merge_does_not_mutate_inputs():
    prev = PatchSet(added={"a.py": "x"}, modified={"b.py": "y"}, deleted=["c.py"])
    new = PatchSet(added={"d.py": "z"}, deleted=["a.py"])
    merge_patches(prev, new)
    assert prev.added == {"a.py": "x"}
    assert prev.modified == {"b.py": "y"}
    assert prev.deleted == ["c.py"]
    assert new.added == {"d.py": "z"}
    assert new.deleted == ["a.py"]
