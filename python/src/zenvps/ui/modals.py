"""Modal dialogs (transfer ownership, ban reason, etc.)."""

from __future__ import annotations

import logging
import re
from typing import Optional

import discord
from discord import ui

from ..security import validate_user_id, ValidationError

log = logging.getLogger(__name__)


class TransferVPSModal(ui.Modal, title="Transfer VPS Ownership"):
    """Modal for transferring a VPS to another Discord user."""

    new_owner = ui.TextInput(
        label="New owner's Discord user ID",
        placeholder="e.g. 100000000000000001 (right-click user → Copy ID)",
        required=True,
        min_length=17,
        max_length=20,
    )

    def __init__(self, vps_id: str, *, brand: str = "ZenVPS"):
        super().__init__(timeout=300)
        self.vps_id = vps_id
        self.brand = brand

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            new_id = validate_user_id(self.new_owner.value.strip())
        except ValidationError as exc:
            return await interaction.response.send_message(
                f"❌ {exc}", ephemeral=True,
            )
        bot = interaction.client
        vps = bot.db.get_vps(self.vps_id)
        if not vps:
            return await interaction.response.send_message(
                "❌ VPS not found.", ephemeral=True,
            )
        if str(vps["owner_id"]) != str(interaction.user.id) and not bot.permissions.is_owner(interaction.user.id):
            return await interaction.response.send_message(
                "❌ You don't have permission to transfer this VPS.", ephemeral=True,
            )
        if bot.db.is_user_banned(new_id):
            return await interaction.response.send_message(
                "❌ The target user is banned.", ephemeral=True,
            )
        bot.db.update_vps(self.vps_id, {"owner_id": new_id})
        bot.db.upsert_user(new_id)
        await interaction.response.send_message(
            f"✅ VPS `{self.vps_id}` transferred to <@{new_id}>.",
            ephemeral=True,
        )


class BanUserModal(ui.Modal, title="Ban User"):
    """Modal for collecting a ban reason."""

    reason = ui.TextInput(
        label="Reason (visible to admins only)",
        placeholder="e.g. mining detected on VPS ABC12345",
        required=False,
        max_length=500,
    )

    def __init__(self, user_id: int, *, brand: str = "ZenVPS"):
        super().__init__(timeout=300)
        self.user_id = user_id
        self.brand = brand

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        was_new = bot.db.ban_user(self.user_id, reason=str(self.reason))
        if was_new:
            await interaction.response.send_message(
                f"✅ <@{self.user_id}> has been banned.\nReason: {self.reason or 'No reason given'}",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                f"ℹ️ <@{self.user_id}> was already banned. Reason updated.",
                ephemeral=True,
            )
