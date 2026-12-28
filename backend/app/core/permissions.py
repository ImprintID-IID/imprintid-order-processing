"""Roles as sets of permissions. To add a role such as Supervisor, add one entry to ROLES."""

from enum import StrEnum


class P(StrEnum):
    ORDERS_SUBMIT = "orders.submit"
    ORDERS_ALL = "orders.all"
    ORDERS_REASSIGN = "orders.reassign"
    DUPLICATES_OVERRIDE = "duplicates.override"
    MAPPINGS_PROPOSE = "mappings.propose"
    MAPPINGS_APPROVE = "mappings.approve"
    USERS_MANAGE = "users.manage"
    REPORTS_VIEW = "reports.view"
    SETTINGS_MANAGE = "settings.manage"
    ACTIVITY_ALL = "activity.all"
    # Change, delete or restore a Master Admin, or make someone one. Without this, they are view-only.
    MASTER_ADMINS_MANAGE = "master_admins.manage"
    USERS_RESTORE = "users.restore"


EMPLOYEE = "employee"
ADMIN = "admin"
MASTER_ADMIN = "master_admin"

ROLES: dict[str, tuple[str, frozenset[P]]] = {
    EMPLOYEE: ("Employee", frozenset({P.ORDERS_SUBMIT, P.MAPPINGS_PROPOSE})),
    ADMIN: ("Admin", frozenset(P) - {P.MASTER_ADMINS_MANAGE, P.USERS_RESTORE}),
    MASTER_ADMIN: ("Master Admin", frozenset(P)),
}


def role_label(role: str) -> str:
    return ROLES[role][0]


def may_manage(actor_role: str, role: str) -> bool:
    """Whether someone may give this role, or change an account that has it."""
    return role != MASTER_ADMIN or P.MASTER_ADMINS_MANAGE in permissions_of(actor_role)


def permissions_of(role: str) -> frozenset[P]:
    return ROLES[role][1] if role in ROLES else frozenset()
