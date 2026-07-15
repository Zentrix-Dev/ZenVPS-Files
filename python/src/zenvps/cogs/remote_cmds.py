"""Remote-access slash commands.

* ``/ssh tmate <vps_id>``  — provision or show tmate session
* ``/ssh sshx <vps_id>``   — provision or show sshx session
* ``/ssh serveo-http <vps_id> <port>``
* ``/ssh serveo-tcp <vps_id> <port>``
* ``/ssh host <vps_id>``    — provision or show host SSH
* ``/ssh revoke <vps_id>``  — revoke all remote sessions for a VPS
"""

from __future__ import annotations

import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from ..security import ValidationError, validate_port, validate_vps_id
from ..ui.embeds import error_embed, success_embed, info_embed, vps_embed

log = logging.getLogger(__name__)


def _resolve_vps_or_reply(interaction: discord.Interaction, bot, vps_id: str):
    try:
        validate_vps_id(vps_id)
    except ValidationError as exc:
        return None, exc
    vps = bot.db.get_vps(vps_id)
    if not vps:
        return None, ValueError(f"VPS `{vps_id}` does not exist.")
    if str(vps["owner_id"]) != str(interaction.user.id) and not bot.permissions.is_admin(interaction):
        return None, PermissionError("This VPS belongs to another user.")
    return vps, None


class RemoteCommands(commands.Cog):
    """Remote-access slash commands."""

    def __init__(self, bot):
        self.bot = bot

    group = app_commands.Group(name="ssh", description="Remote-access backends")

    @group.command(name="tmate", description="Provision or show the tmate session for a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def ssh_tmate(self, interaction: discord.Interaction, vps_id: str):
        if not self.bot.cfg.enable_tmate:
            return await interaction.response.send_message(embed=error_embed("Disabled", "tmate backend is disabled.", brand=self.bot.cfg.brand_name), ephemeral=True)
        vps, err = _resolve_vps_or_reply(interaction, self.bot, vps_id)
        if err:
            return await interaction.response.send_message(embed=error_embed("Error", str(err), brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        if vps.get("tmate_session"):
            # Show existing
            try:
                await interaction.user.send(embed=info_embed("tmate session", f"VPS `{vps_id}`: `{vps['tmate_session']}`", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Sent", "tmate session sent to your DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        updates = await self.bot.remote_tmate.create(vps["container_id"], vps, self.bot.cfg)
        if updates:
            self.bot.db.update_vps(vps_id, updates)
            vps.update(updates)
            try:
                await interaction.user.send(embed=info_embed("tmate session", f"VPS `{vps_id}`: `{vps.get('tmate_session', '')}`", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Provisioned", "tmate session sent to DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed", "Could not capture tmate session.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="sshx", description="Provision or show the sshx session for a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def ssh_sshx(self, interaction: discord.Interaction, vps_id: str):
        if not self.bot.cfg.enable_sshx:
            return await interaction.response.send_message(embed=error_embed("Disabled", "sshx backend is disabled.", brand=self.bot.cfg.brand_name), ephemeral=True)
        vps, err = _resolve_vps_or_reply(interaction, self.bot, vps_id)
        if err:
            return await interaction.response.send_message(embed=error_embed("Error", str(err), brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        if vps.get("sshx_session"):
            try:
                await interaction.user.send(embed=info_embed("sshx session", f"VPS `{vps_id}`: <{vps['sshx_session']}>", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Sent", "sshx session sent to DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        updates = await self.bot.remote_sshx.create(vps["container_id"], vps, self.bot.cfg)
        if updates:
            self.bot.db.update_vps(vps_id, updates)
            vps.update(updates)
            try:
                await interaction.user.send(embed=info_embed("sshx session", f"VPS `{vps_id}`: <{vps['sshx_session']}>", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Provisioned", "sshx session sent to DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed", "Could not capture sshx session.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="serveo-http", description="Forward HTTP to a serveo.net URL")
    @app_commands.describe(vps_id="The VPS ID", port="Container port (1-65535)")
    async def ssh_serveo_http(self, interaction: discord.Interaction, vps_id: str, port: int):
        if not self.bot.cfg.enable_serveo:
            return await interaction.response.send_message(embed=error_embed("Disabled", "serveo backend is disabled.", brand=self.bot.cfg.brand_name), ephemeral=True)
        vps, err = _resolve_vps_or_reply(interaction, self.bot, vps_id)
        if err:
            return await interaction.response.send_message(embed=error_embed("Error", str(err), brand=self.bot.cfg.brand_name), ephemeral=True)
        try:
            validate_port(port)
        except ValidationError as exc:
            return await interaction.response.send_message(embed=error_embed("Invalid Port", str(exc), brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        ok, msg = await self.bot.remote_serveo.create_http(vps["container_id"], vps, self.bot.cfg, port)
        if ok:
            self.bot.db.update_vps(vps_id, {"serveo_url": msg})
            try:
                await interaction.user.send(embed=info_embed("serveo HTTP", f"VPS `{vps_id}` port {port}: <{msg}>", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Forwarded", "URL sent to DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Forward Failed", msg, brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="serveo-tcp", description="Forward a TCP port via serveo.net")
    @app_commands.describe(vps_id="The VPS ID", port="Container port (1-65535)")
    async def ssh_serveo_tcp(self, interaction: discord.Interaction, vps_id: str, port: int):
        if not self.bot.cfg.enable_serveo:
            return await interaction.response.send_message(embed=error_embed("Disabled", "serveo backend is disabled.", brand=self.bot.cfg.brand_name), ephemeral=True)
        vps, err = _resolve_vps_or_reply(interaction, self.bot, vps_id)
        if err:
            return await interaction.response.send_message(embed=error_embed("Error", str(err), brand=self.bot.cfg.brand_name), ephemeral=True)
        try:
            validate_port(port)
        except ValidationError as exc:
            return await interaction.response.send_message(embed=error_embed("Invalid Port", str(exc), brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        ok, public_port, msg = await self.bot.remote_serveo.create_tcp(vps["container_id"], vps, self.bot.cfg, port)
        if ok:
            from ..remote.serveo import _SERVEO_HOST
            try:
                await interaction.user.send(embed=info_embed("serveo TCP", f"VPS `{vps_id}` port {port}:\n`nc {_SERVEO_HOST} {public_port}`", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Forwarded", f"Public port {public_port} sent to DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Forward Failed", msg, brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="host", description="Provision or show host-SSH access for a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def ssh_host(self, interaction: discord.Interaction, vps_id: str):
        if not self.bot.cfg.enable_host_ssh:
            return await interaction.response.send_message(embed=error_embed("Disabled", "Host SSH backend is disabled.", brand=self.bot.cfg.brand_name), ephemeral=True)
        vps, err = _resolve_vps_or_reply(interaction, self.bot, vps_id)
        if err:
            return await interaction.response.send_message(embed=error_embed("Error", str(err), brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        if vps.get("host_ssh_command"):
            try:
                await interaction.user.send(embed=info_embed("Host SSH", f"VPS `{vps_id}`: `{vps['host_ssh_command']}`", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Sent", "Host SSH details sent to DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        updates = await self.bot.remote_host_ssh.create(vps["container_id"], vps, self.bot.cfg)
        if updates:
            self.bot.db.update_vps(vps_id, updates)
            vps.update(updates)
            try:
                await interaction.user.send(embed=info_embed("Host SSH", f"VPS `{vps_id}`: `{vps.get('host_ssh_command', '')}`", brand=self.bot.cfg.brand_name))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("Provisioned", "Host SSH details sent to DMs.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed", "Could not provision host SSH.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="revoke", description="Revoke all remote sessions for a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def ssh_revoke(self, interaction: discord.Interaction, vps_id: str):
        vps, err = _resolve_vps_or_reply(interaction, self.bot, vps_id)
        if err:
            return await interaction.response.send_message(embed=error_embed("Error", str(err), brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        cfg = self.bot.cfg
        if cfg.enable_tmate:
            await self.bot.remote_tmate.revoke(vps["container_id"], vps, cfg)
        if cfg.enable_sshx:
            await self.bot.remote_sshx.revoke(vps["container_id"], vps, cfg)
        if cfg.enable_serveo:
            await self.bot.remote_serveo.revoke(vps["container_id"], vps, cfg)
        if cfg.enable_host_ssh:
            await self.bot.remote_host_ssh.revoke(vps["container_id"], vps, cfg)
        # Clear stored session info
        self.bot.db.update_vps(vps_id, {
            "tmate_session": None, "sshx_session": None,
            "serveo_url": None, "host_ssh_command": None, "host_ssh_port": None,
        })
        await interaction.followup.send(embed=success_embed("Revoked", f"All remote sessions for `{vps_id}` have been terminated.", brand=cfg.brand_name), ephemeral=True)


async def setup(bot):
    await bot.add_cog(RemoteCommands(bot))
