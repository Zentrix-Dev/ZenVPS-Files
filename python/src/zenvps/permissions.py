"""Permission checks (role-based access control).

Three roles are recognised:

* ``OWNER``   — listed in ``cfg.owner_ids``.  Full power, including the
                ability to add/remove admins and reset the database.
* ``ADMIN``   — listed in ``cfg.admin_ids`` OR carrying one of the guild
                roles in ``cfg.admin_role_ids``.  Can manage all VPS, ban
                users, run /admin_stats, /cleanup, etc.
* ``USER``    — everyone else.  Can only manage their own VPS.

The checks in this module are pure functions; they never raise, they just
return ``True`` / ``False``.  Commands that fail the check are responsible
for emitting an appropriate "permission denied" embed.
"""

from __future__ import annotations

from enum import IntFlag
from typing import Iterable, Optional

import discord


class Permission(IntFlag):
    NONE = 0
    USE_BOT = 1 << 0          # Can interact with the bot at all
    CREATE_VPS = 1 << 1       # Can deploy a new VPS
    MANAGE_OWN_VPS = 1 << 2   # Start/stop/restart/remove own VPS
    VIEW_OWN_STATS = 1 << 3
    MANAGE_ANY_VPS = 1 << 4   # Admin: start/stop any user's VPS
    BAN_USERS = 1 << 5
    VIEW_ADMIN_STATS = 1 << 6
    MANAGE_ADMINS = 1 << 7    # Owner only
    RESET_DATABASE = 1 << 8   # Owner only
    ALL = (1 << 9) - 1


class PermissionChecker:
    """Pure permission resolver.

    Instances are cheap; create one per command invocation or share a
    singleton — the checks are stateless.
    """

    def __init__(self, owner_ids: Iterable[int], admin_ids: Iterable[int],
                 admin_role_ids: Iterable[int], banned_user_ids: Iterable[int] = ()):
        self._owner_ids = frozenset(owner_ids)
        self._admin_ids = frozenset(admin_ids)
        self._admin_role_ids = frozenset(admin_role_ids)
        self._banned = frozenset(int(x) for x in banned_user_ids)

    # ------------------------------------------------------------------
    # Role checks
    # ------------------------------------------------------------------

    def is_banned(self, user_id: int) -> bool:
        return user_id in self._banned

    def is_owner(self, user_id: int) -> bool:
        return user_id in self._owner_ids

    def is_admin(self, user_or_interaction) -> bool:
        """Return True if the user is an owner OR an admin OR carries an admin role."""
        if isinstance(user_or_interaction, (discord.Member, discord.User)):
            user_id = user_or_interaction.id
            roles = getattr(user_or_interaction, "roles", []) or []
        elif isinstance(user_or_interaction, discord.Interaction):
            user_id = user_or_interaction.user.id
            roles = getattr(user_or_interaction.user, "roles", []) or []
        else:
            user_id = int(user_or_interaction)
            roles = []
        if user_id in self._owner_ids or user_id in self._admin_ids:
            return True
        return any(r.id in self._admin_role_ids for r in roles)

    # ------------------------------------------------------------------
    # Permission mask
    # ------------------------------------------------------------------

    def permissions_for(self, user_or_interaction) -> Permission:
        if isinstance(user_or_interaction, (discord.Member, discord.User)):
            user_id = user_or_interaction.id
            roles = getattr(user_or_interaction, "roles", []) or []
        elif isinstance(user_or_interaction, discord.Interaction):
            user_id = user_or_interaction.user.id
            roles = getattr(user_or_interaction.user, "roles", []) or []
        else:
            user_id = int(user_or_interaction)
            roles = []

        if self.is_banned(user_id):
            return Permission.NONE

        perms = Permission.USE_BOT | Permission.CREATE_VPS | Permission.MANAGE_OWN_VPS | Permission.VIEW_OWN_STATS

        if self.is_admin(user_or_interaction):
            perms |= Permission.MANAGE_ANY_VPS | Permission.BAN_USERS | Permission.VIEW_ADMIN_STATS
        if self.is_owner(user_id):
            perms |= Permission.MANAGE_ADMINS | Permission.RESET_DATABASE
        return perms

    def can(self, user_or_interaction, perm: Permission) -> bool:
        return bool(self.permissions_for(user_or_interaction) & perm)


def describe(perm: Permission) -> str:
    """Human-readable name for a single-bit permission."""
    names = {
        Permission.USE_BOT: "use the bot",
        Permission.CREATE_VPS: "create VPS",
        Permission.MANAGE_OWN_VPS: "manage own VPS",
        Permission.VIEW_OWN_STATS: "view own stats",
        Permission.MANAGE_ANY_VPS: "manage any VPS",
        Permission.BAN_USERS: "ban users",
        Permission.VIEW_ADMIN_STATS: "view admin stats",
        Permission.MANAGE_ADMINS: "manage admins",
        Permission.RESET_DATABASE: "reset the database",
    }
    return names.get(perm, str(perm))
