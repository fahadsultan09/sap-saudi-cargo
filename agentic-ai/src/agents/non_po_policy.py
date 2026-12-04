"""Non-PO eligibility policy (flow document, Step 5).

The policy is data, not code. Finance and Procurement have not yet approved the rules
(document section 9), so the default is no policy at all: every non-PO invoice is held
with UNKNOWN_POLICY until a policy is supplied. Never assume eligibility.

Pure logic: no SAP calls, no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from messages import say


class PolicyOutcome(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    NOT_ELIGIBLE = "NOT_ELIGIBLE"  # request a PO or approved evidence
    PROHIBITED = "PROHIBITED"  # hold or escalate under policy; never auto-reject
    UNKNOWN_POLICY = "UNKNOWN_POLICY"  # no policy, or not enough data to apply it


@dataclass(frozen=True)
class CategoryRule:
    category: str
    company_codes: frozenset[str]
    max_amount: Decimal | None = None
    requires_contract: bool = False


@dataclass(frozen=True)
class NonPoPolicy:
    name: str
    version: str
    rules: tuple[CategoryRule, ...] = ()
    prohibited: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PolicyDecision:
    outcome: PolicyOutcome
    reason: str


def _amount(raw: object) -> Decimal | None:
    try:
        value = Decimal(str(raw).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def evaluate_non_po(
    invoice: Mapping[str, object], policy: NonPoPolicy | None
) -> PolicyDecision:
    """Apply the approved non-PO policy to one invoice. Missing policy or data means hold."""
    if policy is None or (not policy.rules and not policy.prohibited):
        return PolicyDecision(
            PolicyOutcome.UNKNOWN_POLICY,
            say(
                "NONPO_NO_POLICY",
                "No approved non-PO policy is configured; hold for Finance clarification.",
            ),
        )

    category = str(invoice.get("invoice_category") or "").strip()
    if not category:
        return PolicyDecision(
            PolicyOutcome.UNKNOWN_POLICY,
            say(
                "NONPO_NO_CATEGORY",
                "Invoice category was not extracted; hold until it is known.",
            ),
        )

    if category in policy.prohibited:
        return PolicyDecision(
            PolicyOutcome.PROHIBITED,
            say(
                "NONPO_PROHIBITED",
                "{category} invoices must not be processed without a PO.",
                category=category,
            ),
        )

    rule = next((r for r in policy.rules if r.category == category), None)
    if rule is None:
        return PolicyDecision(
            PolicyOutcome.NOT_ELIGIBLE,
            say(
                "NONPO_NO_RULE",
                "No non-PO rule exists for {category}.",
                category=category,
            ),
        )

    company = str(invoice.get("company_code") or "").strip()
    if company not in rule.company_codes:
        return PolicyDecision(
            PolicyOutcome.NOT_ELIGIBLE,
            say(
                "NONPO_COMPANY",
                "Company code {company} is not covered for {category}.",
                company=company,
                category=category,
            ),
        )

    if rule.max_amount is not None:
        amount = _amount(invoice.get("total_amount"))
        if amount is None:
            return PolicyDecision(
                PolicyOutcome.UNKNOWN_POLICY,
                say(
                    "NONPO_NO_AMOUNT",
                    "Invoice amount could not be read; cannot apply the limit.",
                ),
            )
        if amount > rule.max_amount:
            return PolicyDecision(
                PolicyOutcome.NOT_ELIGIBLE,
                say(
                    "NONPO_OVER_LIMIT",
                    "Amount {amount} exceeds the non-PO limit {limit} for {category}.",
                    amount=f"{amount:.2f}",
                    limit=f"{rule.max_amount:.2f}",
                    category=category,
                ),
            )

    if rule.requires_contract and not invoice.get("contract_reference"):
        return PolicyDecision(
            PolicyOutcome.NOT_ELIGIBLE,
            say(
                "NONPO_NEEDS_CONTRACT",
                "{category} needs contract evidence.",
                category=category,
            ),
        )

    return PolicyDecision(
        PolicyOutcome.ELIGIBLE,
        say(
            "NONPO_ELIGIBLE",
            "Non-PO route permitted for {category} under {policy} v{version}.",
            category=category,
            policy=policy.name,
            version=policy.version,
        ),
    )
