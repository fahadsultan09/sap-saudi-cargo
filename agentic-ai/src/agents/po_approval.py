"""PO approval determination: release status of a PO and the approver for each pending release code.

Implements Part A (Steps 1-4) and Step 5 of the PO approval scenario. It reads only through the
SAPReader methods, so the same logic runs on the Excel exports and, later, on OData.

This module never releases, approves or posts anything. A PO that cannot be classified goes to
configuration review. It is never assumed to be approved.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from integrations.sap_odata.client import ODataError


class ApprovalState(StrEnum):
    FULLY_RELEASED = "FULLY_RELEASED"
    PARTIALLY_RELEASED = "PARTIALLY_RELEASED"
    NOT_RELEASED = "NOT_RELEASED"
    NO_CLASSIC_STRATEGY = "NO_CLASSIC_STRATEGY"
    DELETED = "DELETED"
    CONFIG_REVIEW = "CONFIG_REVIEW"
    UNKNOWN = "UNKNOWN"


# Next action per state, taken from the scenario's expected outcomes.
NEXT_ACTION: dict[ApprovalState, str] = {
    ApprovalState.FULLY_RELEASED: "Continue invoice validation",
    ApprovalState.PARTIALLY_RELEASED: "Hold invoice processing pending release",
    ApprovalState.NOT_RELEASED: "Route to PO approval workflow",
    ApprovalState.NO_CLASSIC_STRATEGY: "Check flexible workflow or PO configuration",
    ApprovalState.DELETED: "Block or investigate the PO",
    ApprovalState.CONFIG_REVIEW: "Flag the PO for release configuration review",
    ApprovalState.UNKNOWN: "Resolve the missing source before continuing",
}


@dataclass(frozen=True)
class ReleaseConfig:
    """Meanings that depend on the SAP configuration. Each one comes from an environment variable.

    released_markers: FRGZU characters that mean "this release step is done". Position n of FRGZU
        belongs to the n-th release code of the strategy. Verify this against the configuration.
    pending_markers: FRGRL values meaning "release not yet completely effected".
    final_indicators: FRGKE values meaning "fully released". Empty until configured, so a PO whose
        steps are all released goes to configuration review instead of being called approved.
    """

    released_markers: frozenset[str] = frozenset({"X"})
    pending_markers: frozenset[str] = frozenset({"X"})
    final_indicators: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ReleaseConfig:
        env = os.environ if env is None else env

        def values(name: str, default: frozenset[str]) -> frozenset[str]:
            raw = env.get(name)
            if raw is None:
                return default
            return frozenset(v.strip() for v in raw.split(",") if v.strip())

        return cls(
            released_markers=values("PO_RELEASED_MARKERS", frozenset({"X"})),
            pending_markers=values("PO_PENDING_MARKERS", frozenset({"X"})),
            final_indicators=values("PO_FINAL_RELEASE_INDICATORS", frozenset()),
        )


class ApprovalReader(Protocol):
    """The SAPReader methods this module uses."""

    def get_po_release(self, po_number: str) -> dict[str, Any] | None: ...

    def get_release_strategy_codes(
        self, release_group: str, strategy: str
    ) -> list[str] | None: ...

    def get_release_code(
        self, release_group: str, code: str
    ) -> dict[str, Any] | None: ...

    def get_release_code_users(
        self, release_group: str, code: str, plant: str = ""
    ) -> list[str]: ...


@dataclass
class ReleaseStep:
    position: int
    code: str
    released: bool
    workflow_role: str = ""  # FRGWF from T16FC
    approvers: list[str] = field(default_factory=list)  # only for pending steps
    note: str = ""


@dataclass
class PoApproval:
    po_number: str
    state: ApprovalState
    next_action: str
    reasons: list[str] = field(default_factory=list)
    release_group: str = ""
    release_strategy: str = ""
    release_steps: list[ReleaseStep] = field(default_factory=list)
    next_release_code: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["state"] = self.state.value
        return data


def assess_po_approval(
    reader: ApprovalReader,
    po_number: str,
    *,
    plant: str = "",
    config: ReleaseConfig | None = None,
) -> PoApproval:
    """Release status of a PO and the approver for each pending release code.

    A missing SAP export (ODataError) returns UNKNOWN with the reason, so the caller can show it
    and carry on with the other checks.
    """
    config = config or ReleaseConfig.from_env()
    try:
        return _assess(reader, po_number, plant, config)
    except ODataError as exc:
        return _result(po_number, ApprovalState.UNKNOWN, [str(exc)])


def _result(
    po_number: str,
    state: ApprovalState,
    reasons: list[str],
    release_group: str = "",
    release_strategy: str = "",
    steps: list[ReleaseStep] | None = None,
    next_code: str = "",
) -> PoApproval:
    return PoApproval(
        po_number=po_number,
        state=state,
        next_action=NEXT_ACTION[state],
        reasons=reasons,
        release_group=release_group,
        release_strategy=release_strategy,
        release_steps=steps or [],
        next_release_code=next_code,
    )


def _assess(
    reader: ApprovalReader, po_number: str, plant: str, config: ReleaseConfig
) -> PoApproval:
    header = reader.get_po_release(po_number)
    if header is None:
        return _result(
            po_number, ApprovalState.UNKNOWN, ["PO not found in the PO header export"]
        )

    po = header["po_number"]
    if header["is_deleted"]:
        return _result(
            po, ApprovalState.DELETED, ["Deletion indicator is set on the PO header"]
        )

    group, strategy = header["release_group"], header["release_strategy"]
    if not group or not strategy:
        return _result(
            po,
            ApprovalState.NO_CLASSIC_STRATEGY,
            ["No release group or release strategy is set on the PO"],
        )

    def config_review(reason: str) -> PoApproval:
        return _result(po, ApprovalState.CONFIG_REVIEW, [reason], group, strategy)

    # Step 3: the strategy's release codes, in sequence.
    slots = reader.get_release_strategy_codes(group, strategy)
    if slots is None:
        return config_review(
            f"Release strategy {strategy} is not in T16FS for group {group}"
        )
    codes = [c for c in slots if c]
    if not codes:
        return config_review(f"Release strategy {strategy} has no release codes")
    if slots[: len(codes)] != codes:
        return config_review(
            f"Release codes of strategy {strategy} are not in sequence"
        )

    steps: list[ReleaseStep] = []
    for position, code in enumerate(codes, start=1):
        meta = reader.get_release_code(group, code)
        if meta is None:
            return config_review(
                f"Release code {code} is in the strategy but not in T16FC"
            )
        steps.append(
            ReleaseStep(
                position=position,
                code=code,
                released=False,
                workflow_role=meta["workflow_role"],
            )
        )

    # Step 4: which steps are done, from FRGZU and FRGRL.
    status = header["release_status"]
    if status[len(codes) :].strip():
        return config_review("FRGZU has positions beyond the strategy's release codes")

    seen_pending = False
    for step in steps:
        ch = status[step.position - 1] if step.position <= len(status) else ""
        if ch in config.released_markers:
            if seen_pending:
                return config_review(
                    f"Release step {step.position} is released before an earlier step"
                )
            step.released = True
        elif ch.strip() == "":
            seen_pending = True
        else:
            return config_review(
                f"FRGZU position {step.position} has unexpected value {ch!r}"
            )

    released = [s for s in steps if s.released]
    pending = [s for s in steps if not s.released]
    pending_flag = header["release_pending"] in config.pending_markers

    if not pending:
        if pending_flag:
            return config_review(
                "All release steps are set, but release is still flagged as not complete"
            )
        if header["release_indicator"] not in config.final_indicators:
            return config_review(
                f"Final release indicator {header['release_indicator']!r} is not mapped "
                "in PO_FINAL_RELEASE_INDICATORS"
            )
        state, next_code = ApprovalState.FULLY_RELEASED, ""
    else:
        state = (
            ApprovalState.PARTIALLY_RELEASED if released else ApprovalState.NOT_RELEASED
        )
        next_code = pending[0].code

    # Step 5: the approver for each pending step. The creator is never assigned as approver.
    reasons: list[str] = []
    creator = header["creator"]
    for step in pending:
        role = step.workflow_role
        if role == "1":
            users = reader.get_release_code_users(group, step.code, plant)
            eligible = [u for u in users if u != creator]
            if creator in users:
                step.note = "PO creator is assigned to this code and was excluded"
            if eligible:
                step.approvers = eligible
            else:
                step.note = step.note or "No user assigned in T16FW"
                reasons.append(
                    f"Approver not found for release code {step.code} (T16FW)"
                )
        elif role == "":
            step.note = (
                "No workflow role resolution: check release authorizations (M_EINK_FRG)"
            )
        elif role == "2":
            step.note = "Role assignment through T16F_PROCESSORS: check the processor assignment"
        elif role == "9":
            step.note = "Role assignment through a user exit: check the enhancement"
        else:
            step.note = f"Unknown FRGWF value {role!r}: check T16FC"
            reasons.append(f"Unknown FRGWF value {role!r} for release code {step.code}")

    return _result(po, state, reasons, group, strategy, steps, next_code)
