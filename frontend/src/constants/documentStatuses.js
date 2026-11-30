export const ROLES = {
    APPROVER: "APPROVER",
    PROCESSOR: "PROCESSOR",
};

export const DOCUMENT_STATUSES = {
    NEEDS_REVIEW: "NEEDS REVIEW",
    RETURNED: "RETURNED",
    PENDING_APPROVAL: "PENDING APPROVAL",
    PROCESSING_ERROR: "PROCESSING ERROR",
    APPROVED: "APPROVED",
    REJECTED: "REJECTED",
    POSTING: "POSTING",
    POSTED: "POSTED",
    POSTING_ERROR: "POSTING ERROR",
};

export const APPROVER_VISIBLE_STATUSES = new Set([
    DOCUMENT_STATUSES.NEEDS_REVIEW,
    DOCUMENT_STATUSES.RETURNED,
    DOCUMENT_STATUSES.PENDING_APPROVAL,
    DOCUMENT_STATUSES.APPROVED,
    DOCUMENT_STATUSES.REJECTED,
    DOCUMENT_STATUSES.POSTING,
    DOCUMENT_STATUSES.POSTED,
    DOCUMENT_STATUSES.POSTING_ERROR,
]);

export const PROCESSOR_VISIBLE_STATUSES = new Set([
    DOCUMENT_STATUSES.NEEDS_REVIEW,
    DOCUMENT_STATUSES.RETURNED,
    DOCUMENT_STATUSES.PROCESSING_ERROR,
    DOCUMENT_STATUSES.APPROVED,
    DOCUMENT_STATUSES.REJECTED,
    DOCUMENT_STATUSES.POSTING,
    DOCUMENT_STATUSES.POSTED,
    DOCUMENT_STATUSES.POSTING_ERROR,
]);

export const ROLE_VISIBLE_STATUSES = {
    [ROLES.APPROVER]: APPROVER_VISIBLE_STATUSES,
    [ROLES.PROCESSOR]: PROCESSOR_VISIBLE_STATUSES,
};

export const STATUS_META = {
    [DOCUMENT_STATUSES.NEEDS_REVIEW]: { label: "Needs Review", variant: "warning" },
    [DOCUMENT_STATUSES.RETURNED]: { label: "Returned", variant: "warning" },
    [DOCUMENT_STATUSES.PENDING_APPROVAL]: { label: "Pending Approval", variant: "info" },
    [DOCUMENT_STATUSES.PROCESSING_ERROR]: { label: "Processing Error", variant: "danger" },
    [DOCUMENT_STATUSES.APPROVED]: { label: "Approved", variant: "success" },
    [DOCUMENT_STATUSES.REJECTED]: { label: "Rejected", variant: "danger" },
    [DOCUMENT_STATUSES.POSTING]: { label: "Posting", variant: "info" },
    [DOCUMENT_STATUSES.POSTED]: { label: "Posted", variant: "success" },
    [DOCUMENT_STATUSES.POSTING_ERROR]: { label: "Posting Error", variant: "danger" },
};

export function getVisibleStatuses(role) {
    const set = ROLE_VISIBLE_STATUSES[role];
    return set ? Array.from(set) : [];
}

export function canViewStatus(role, status) {
    const set = ROLE_VISIBLE_STATUSES[role];
    return set ? set.has(status) : false;
}