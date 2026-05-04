import json

import pytest

from models import PatchSet
from repos.local import Repository


@pytest.fixture
def repo(tmp_path):
    r = Repository(str(tmp_path / "repo"))
    r.init_repo()
    return r


@pytest.mark.unit
@pytest.mark.unit
def test_init_creates_directories(repo):
    assert repo.main.is_dir()
    assert repo.working.is_dir()
    assert repo.commits.is_dir()


@pytest.mark.unit
@pytest.mark.unit
def test_read_empty_tree(repo):
    assert repo.read_main_tree() == {}


@pytest.mark.unit
def test_write_and_read_tree(repo):
    tree = {"app/main.py": "print('hello')", "requirements.txt": "fastapi"}
    repo.write_tree(tree, repo.main)
    assert repo.read_main_tree() == tree


@pytest.mark.unit
def test_apply_patch_adds_files(repo):
    patch = PatchSet(added={"new.py": "# new"})
    result = repo.apply_patch(patch)
    assert result["new.py"] == "# new"


@pytest.mark.unit
def test_apply_patch_modifies_files(repo):
    repo.write_tree({"existing.py": "old"}, repo.main)
    patch = PatchSet(modified={"existing.py": "updated"})
    result = repo.apply_patch(patch)
    assert result["existing.py"] == "updated"


@pytest.mark.unit
def test_apply_patch_deletes_files(repo):
    repo.write_tree({"to_delete.py": "bye"}, repo.main)
    patch = PatchSet(deleted=["to_delete.py"])
    result = repo.apply_patch(patch)
    assert "to_delete.py" not in result


@pytest.mark.unit
def test_apply_patch_preserves_untouched_files(repo):
    repo.write_tree({"keep.py": "keep me"}, repo.main)
    patch = PatchSet(added={"new.py": "new"})
    result = repo.apply_patch(patch)
    assert result["keep.py"] == "keep me"


@pytest.mark.unit
def test_commit_updates_main(repo):
    patch = PatchSet(added={"app.py": "# app"})
    repo.commit(patch, story_title="Add app")
    assert repo.read_main_tree() == {"app.py": "# app"}


@pytest.mark.unit
def test_commit_creates_snapshot_directory(repo):
    patch = PatchSet(added={"app.py": "# app"})
    slug = repo.commit(patch, story_title="Add app")
    assert (repo.commits / slug).is_dir()


@pytest.mark.unit
def test_commit_writes_meta_json(repo):
    patch = PatchSet(added={"app.py": "x"}, deleted=["old.py"])
    slug = repo.commit(patch, story_title="My Story")
    meta_path = repo.commits / slug / "_meta.json"
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text())
    assert meta["story"] == "My Story"
    assert "app.py" in meta["files_added"]
    assert "old.py" in meta["files_deleted"]


@pytest.mark.unit
def test_commit_slug_contains_sanitized_title(repo):
    slug = repo.commit(PatchSet(added={"f.py": "x"}), story_title="Add Login")
    assert "Add_Login" in slug


@pytest.mark.unit
def test_commit_accumulates_across_stories(repo):
    repo.commit(PatchSet(added={"a.py": "a"}), story_title="story-a")
    repo.commit(PatchSet(added={"b.py": "b"}), story_title="story-b")
    tree = repo.read_main_tree()
    assert "a.py" in tree
    assert "b.py" in tree


@pytest.mark.unit
def test_list_commits_empty(repo):
    assert repo.list_commits() == []


@pytest.mark.unit
def test_list_commits_after_commits(repo):
    repo.commit(PatchSet(added={"a.py": "x"}), "story-one")
    repo.commit(PatchSet(added={"b.py": "y"}), "story-two")
    commits = repo.list_commits()
    assert len(commits) == 2


@pytest.mark.unit
def test_list_commits_sorted(repo):
    repo.commit(PatchSet(added={"a.py": "x"}), "first")
    repo.commit(PatchSet(added={"b.py": "y"}), "second")
    commits = repo.list_commits()
    assert commits == sorted(commits)
