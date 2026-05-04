import pytest

from models import (
    Backlog,
    CodeIncrement,
    ExecutionResult,
    PatchSet,
    UserStory,
    WorkflowState,
)


@pytest.mark.unit
def test_workflow_state_defaults():
    state = WorkflowState()
    assert state.current_story is None
    assert state.revision_count == 0
    assert state.consecutive_rejection_threshold == 3
    assert state.bug_fix_count == 0
    assert state.max_bug_fixes == 3
    assert state.qa_feedback_history == []
    assert state.pending_stories == []
    assert state.hitl_decisions == []
    assert state.artifact is None


def test_patchset_defaults_empty():
    patch = PatchSet()
    assert patch.added == {}
    assert patch.modified == {}
    assert patch.deleted == []


def test_code_increment_optional_fields():
    artifact = CodeIncrement(patch=PatchSet())
    assert artifact.branch is None
    assert artifact.pr_number is None


def test_user_story_no_issue_number():
    story = UserStory(title="t", description="d", acceptance_criteria=[])
    assert story.issue_number is None


def test_backlog_stories_list():
    backlog = Backlog(
        stories=[
            UserStory(title="S1", description="d", acceptance_criteria=["c1"]),
            UserStory(title="S2", description="d", acceptance_criteria=[]),
        ]
    )
    assert len(backlog.stories) == 2


def test_execution_result_output_both_sections():
    result = ExecutionResult(success=True, exit_code=0, test_output="PASSED", smoke_output="SMOKE PASS")
    assert "=== Tests ===" in result.output
    assert "=== Smoke tests ===" in result.output
    assert "PASSED" in result.output
    assert "SMOKE PASS" in result.output


def test_execution_result_output_empty():
    result = ExecutionResult(success=True, exit_code=0, test_output="", smoke_output="")
    assert result.output == "(no output)"


def test_execution_result_output_tests_only():
    result = ExecutionResult(success=True, exit_code=0, test_output="ok", smoke_output="")
    assert "=== Tests ===" in result.output
    assert "=== Smoke tests ===" not in result.output


def test_execution_result_output_smoke_only():
    result = ExecutionResult(success=False, exit_code=1, test_output="", smoke_output="SMOKE FAIL")
    assert "=== Smoke tests ===" in result.output
    assert "=== Tests ===" not in result.output
