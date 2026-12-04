"""Tests for the PO approval scenario (release status and approver per release code).

Uses a fake reader, so no Excel exports are needed. Run from the project root:
    PYTHONPATH=src pytest tests/test_po_approval.py
"""

from __future__ import annotations

import sys
import types

import pytest

try:  # the real ODataError when the full project is on the path
    from integrations.sap_odata.client import ODataError  # noqa: F401
except ImportError:  # standalone checkout: a stand-in with the same name
    client = types.ModuleType("integrations.sap_odata.client")

    class ODataError(Exception):
        NOT_CONFIGURED = "NOT_CONFIGURED"

        def __init__(self, code: str, message: str):
            super().__init__(message)
            self.code = code

    client.ODataError = ODataError
    for name in ("integrations", "integrations.sap_odata"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["integrations.sap_odata.client"] = client

from agents.po_approval import (
    ApprovalState,
    ReleaseConfig,
    assess_po_approval,
)  # noqa: E402

FINAL = ReleaseConfig(final_indicators=frozenset({"2"}))


class FakeReader:
    def __init__(
        self,
        header=None,
        slots=None,
        codes=None,
        users=None,
        missing_export=False,
    ):
        self.header = header
        self.slots = slots
        self.codes = codes or {}
        self.users = users or {}
        self.missing_export = missing_export

    def _maybe_fail(self):
        if self.missing_export:
            raise sys.modules["integrations.sap_odata.client"].ODataError(
                "NOT_CONFIGURED", "SAP Excel export not found: T16FS.xlsx"
            )

    def get_po_release(self, po_number):
        self._maybe_fail()
        return self.header

    def get_release_strategy_codes(self, release_group, strategy):
        self._maybe_fail()
        return self.slots

    def get_release_code(self, release_group, code):
        return self.codes.get(code)

    def get_release_code_users(self, release_group, code, plant=""):
        return self.users.get(code, [])


def header(**overrides):
    base = {
        "po_number": "4500001234",
        "creator": "1001",
        "release_group": "R1",
        "release_strategy": "S1",
        "release_indicator": "2",
        "release_status": "XX",
        "release_pending": "",
        "is_deleted": False,
    }
    base.update(overrides)
    return base


TWO_CODES = ["A1", "A2", "", "", "", "", "", ""]
CODES = {
    "A1": {"code": "A1", "workflow_role": "1", "description": "Department manager"},
    "A2": {"code": "A2", "workflow_role": "1", "description": "Finance manager"},
}


def test_fully_released_with_mapped_final_indicator():
    reader = FakeReader(header(), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.FULLY_RELEASED
    assert result.next_action == "Continue invoice validation"
    assert all(step.released for step in result.release_steps)


def test_all_released_without_final_mapping_goes_to_config_review():
    reader = FakeReader(header(), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=ReleaseConfig())
    assert result.state is ApprovalState.CONFIG_REVIEW
    assert "not mapped" in result.reasons[0]


def test_partially_released_resolves_approver_for_next_step():
    reader = FakeReader(
        header(release_status="X"),
        TWO_CODES,
        CODES,
        users={"A2": ["2002", "2003"]},
    )
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.PARTIALLY_RELEASED
    assert result.next_release_code == "A2"
    assert result.release_steps[0].released is True
    assert result.release_steps[1].approvers == ["2002", "2003"]


def test_not_released_routes_to_first_code():
    reader = FakeReader(
        header(release_status=""), TWO_CODES, CODES, users={"A1": ["2001"]}
    )
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.NOT_RELEASED
    assert result.next_release_code == "A1"
    assert result.release_steps[0].approvers == ["2001"]


def test_creator_is_never_the_approver():
    reader = FakeReader(
        header(release_status="", creator="2001"),
        TWO_CODES,
        CODES,
        users={"A1": ["2001"]},
    )
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    step = result.release_steps[0]
    assert step.approvers == []
    assert "excluded" in step.note
    assert "Approver not found" in result.reasons[0]


def test_deleted_po_is_blocked():
    reader = FakeReader(header(is_deleted=True), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.DELETED
    assert result.next_action == "Block or investigate the PO"


def test_no_strategy_is_not_treated_as_approved():
    reader = FakeReader(header(release_group="", release_strategy=""), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.NO_CLASSIC_STRATEGY


def test_strategy_missing_from_t16fs_is_config_review():
    reader = FakeReader(header(), None, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.CONFIG_REVIEW


def test_gap_in_strategy_sequence_is_config_review():
    reader = FakeReader(header(), ["A1", "", "A3", "", "", "", "", ""], CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.CONFIG_REVIEW
    assert "not in sequence" in result.reasons[0]


def test_release_code_missing_from_t16fc_is_config_review():
    reader = FakeReader(header(), TWO_CODES, {"A1": CODES["A1"]})
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.CONFIG_REVIEW
    assert "A2" in result.reasons[0]


def test_release_out_of_order_is_config_review():
    reader = FakeReader(header(release_status=" X"), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.CONFIG_REVIEW
    assert "before an earlier step" in result.reasons[0]


def test_unexpected_frgzu_character_is_config_review():
    reader = FakeReader(header(release_status="Z"), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.CONFIG_REVIEW


def test_frgzu_longer_than_strategy_is_config_review():
    reader = FakeReader(header(release_status="XXX"), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.CONFIG_REVIEW


def test_pending_flag_on_complete_release_is_config_review():
    reader = FakeReader(header(release_pending="X"), TWO_CODES, CODES)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.CONFIG_REVIEW


def test_missing_export_is_unknown_not_approved():
    reader = FakeReader(missing_export=True)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    assert result.state is ApprovalState.UNKNOWN
    assert "T16FS" in result.reasons[0]


def test_po_not_found_is_unknown():
    reader = FakeReader(header=None)
    result = assess_po_approval(reader, "9999999999", config=FINAL)
    assert result.state is ApprovalState.UNKNOWN


@pytest.mark.parametrize("role", ["2", "9", ""])
def test_non_worklist_roles_are_flagged_not_assigned(role):
    codes = {"A1": {"code": "A1", "workflow_role": role, "description": ""}}
    reader = FakeReader(header(release_status=""), ["A1"] + [""] * 7, codes)
    result = assess_po_approval(reader, "4500001234", config=FINAL)
    step = result.release_steps[0]
    assert step.approvers == []
    assert step.note


def test_config_from_env_reads_values():
    cfg = ReleaseConfig.from_env(
        {"PO_FINAL_RELEASE_INDICATORS": "2, 3", "PO_RELEASED_MARKERS": "X,Y"}
    )
    assert cfg.final_indicators == frozenset({"2", "3"})
    assert cfg.released_markers == frozenset({"X", "Y"})
    assert cfg.pending_markers == frozenset({"X"})


def test_to_dict_uses_plain_state_value():
    reader = FakeReader(
        header(release_status=""), TWO_CODES, CODES, users={"A1": ["2001"]}
    )
    data = assess_po_approval(reader, "4500001234", config=FINAL).to_dict()
    assert data["state"] == "NOT_RELEASED"
    assert data["release_steps"][0]["approvers"] == ["2001"]
