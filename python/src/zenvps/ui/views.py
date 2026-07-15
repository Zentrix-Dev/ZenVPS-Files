"""Persistent UI views (buttons, selects) for VPS management."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import discord
from discord import ui

from .embeds import vps_embed, error_embed, success_embed, info_embed

log = logging.getLogger(__name__)


class VPSManagementView(ui.View):
    """Persistent buttons for managing a single VPS.

    Designed to be passed to :meth:`discord.Interaction.original_response` so
    it stays attached to the message after the command returns.
    """

    def __init__(self, vps_id: str, *, owner_id: int, is_admin: bool, brand: str = "ZenVPS"):
        super().__init__(timeout=300)
        self.vps_id = vps_id
        self.owner_id = owner_id
        self.is_admin = is_admin
        self.brand = brand
        # If user is not the owner and not admin, disable everything
        if not is_admin:
            for item in self.children:
                item.disabled = True

    async def _get_vps(self, bot) -> Optional[dict]:
        return bot.db.get_vps(self.vps_id)

    async def _refresh(self, interaction: discord.Interaction, bot) -> None:
        vps = await self._get_vps(bot)
        if not vps:
            await interaction.message.edit(
                embed=error_embed("VPS Not Found",
                                   "This VPS no longer exists.",
                                   brand=self.brand),
                view=None,
            )
            return
        await interaction.message.edit(embed=vps_embed(vps, brand=self.brand), view=self)

    @ui.button(label="Start", style=discord.ButtonStyle.green, emoji="▶️")
    async def start_btn(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.defer(ephemeral=True)
        bot = interaction.client
        vps = await self._get_vps(bot)
        if not vps:
            return await interaction.followup.send(embed=error_embed("Not found"), ephemeral=True)
        if vps.get("status") == "suspended":
            return await interaction.followup.send(
                embed=error_embed("Suspended", "This VPS is suspended. Contact an admin."),
                ephemeral=True,
            )
        res = await bot.docker.start(vps["container_id"])
        if res.ok:
            bot.db.update_vps(self.vps_id, {"status": "running"})
            await interaction.followup.send(embed=success_embed("Started"), ephemeral=True)
        else:
            await interaction.followup.send(
                embed=error_embed("Failed", res.stderr_text()[:500]), ephemeral=True,
            )
        await self._refresh(interaction, bot)

    @ui.button(label="Stop", style=discord.ButtonStyle.red, emoji="⏹️")
    async def stop_btn(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.defer(ephemeral=True)
        bot = interaction.client
        vps = await self._get_vps(bot)
        if not vps:
            return await interaction.followup.send(embed=error_embed("Not found"), ephemeral=True)
        res = await bot.docker.stop(vps["container_id"])
        if res.ok:
            bot.db.update_vps(self.vps_id, {"status": "stopped"})
            await interaction.followup.send(embed=success_embed("Stopped"), ephemeral=True)
        else:
            await interaction.followup.send(
                embed=error_embed("Failed", res.stderr_text()[:500]), ephemeral=True,
            )
        await self._refresh(interaction, bot)

    @ui.button(label="Restart", style=discord.ButtonStyle.blurple, emoji="🔄")
    async def restart_btn(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.defer(ephemeral=True)
        bot = interaction.client
        vps = await self._get_vps(bot)
        if not vps:
            return await interaction.followup.send(embed=error_embed("Not found"), ephemeral=True)
        res = await bot.docker.restart(vps["container_id"])
        if res.ok:
            bot.db.increment_restart(self.vps_id)
            await interaction.followup.send(embed=success_embed("Restarted"), ephemeral=True)
        else:
            await interaction.followup.send(
                embed=error_embed("Failed", res.stderr_text()[:500]), ephemeral=True,
            )
        await self._refresh(interaction, bot)

    @ui.button(label="Regen SSH", style=discord.ButtonStyle.grey, emoji="🔑")
    async def regen_ssh_btn(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.defer(ephemeral=True)
        bot = interaction.client
        vps = await self._get_vps(bot)
        if not vps:
            return await interaction.followup.send(embed=error_embed("Not found"), ephemeral=True)
        # Re-provision tmate session
        updates = {}
        if bot.cfg.enable_tmate:
            updates.update(await bot.remote_tmate.create(vps["container_id"], vps, bot.cfg))
        if updates:
            bot.db.update_vps(self.vps_id, updates)
            vps.update(updates)
            try:
                await interaction.user.send(embed=info_embed(
                    "New SSH session",
                    f"VPS `{self.vps_id}`: `{vps.get('tmate_session', '')}`",
                    brand=self.brand,
                ))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("SSH regenerated — check DMs"), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed to regenerate SSH"), ephemeral=True)

    @ui.button(label="Delete", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def delete_btn(self, interaction: discord.Interaction, _: ui.Button):
        await interaction.response.defer(ephemeral=True)
        bot = interaction.client
        vps = await self._get_vps(bot)
        if not vps:
            return await interaction.followup.send(embed=error_embed("Not found"), ephemeral=True)
        # Revoke all remote sessions
        if bot.cfg.enable_tmate:
            await bot.remote_tmate.revoke(vps["container_id"], vps, bot.cfg)
        if bot.cfg.enable_sshx:
            await bot.remote_sshx.revoke(vps["container_id"], vps, bot.cfg)
        if bot.cfg.enable_serveo:
            await bot.remote_serveo.revoke(vps["container_id"], vps, bot.cfg)
        if bot.cfg.enable_host_ssh:
            await bot.remote_host_ssh.revoke(vps["container_id"], vps, bot.cfg)
        await bot.docker.remove(vps["container_id"], force=True)
        bot.db.remove_vps(self.vps_id)
        await interaction.message.edit(
            embed=success_embed("Deleted", f"VPS `{self.vps_id}` has been removed."),
            view=None,
        )
