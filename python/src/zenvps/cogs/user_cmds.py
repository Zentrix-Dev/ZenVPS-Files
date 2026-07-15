"""User-facing slash commands.

Includes:
* ``/deploy``               — create a new VPS
* ``/list``                 — list your VPS
* ``/vps start|stop|restart|delete|regen-ssh``
* ``/vps info``             — show details for one VPS
* ``/vps stats``            — live CPU/RAM of one VPS
* ``/vps transfer``         — transfer to another user
* ``/vps shell``            — show shell connection options
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from ..security import (
    ValidationError,
    generate_vps_id,
    validate_cpu_cores,
    validate_disk_mb,
    validate_docker_image,
    validate_memory_mb,
    validate_vps_id,
)
from ..ui.embeds import (
    error_embed, success_embed, info_embed, vps_embed, list_embed,
)
from ..ui.views import VPSManagementView
from ..ui.modals import TransferVPSModal

log = logging.getLogger(__name__)


class UserCommands(commands.Cog):
    """User-facing VPS commands."""

    def __init__(self, bot):
        self.bot = bot

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _resolve_vps(self, interaction: discord.Interaction, vps_id: str) -> Optional[dict]:
        try:
            validate_vps_id(vps_id)
        except ValidationError as exc:
            await interaction.response.send_message(embed=error_embed("Invalid VPS ID", str(exc), brand=self.bot.cfg.brand_name), ephemeral=True)
            return None
        vps = self.bot.db.get_vps(vps_id)
        if not vps:
            await interaction.response.send_message(embed=error_embed("Not Found", f"VPS `{vps_id}` does not exist.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return None
        if str(vps["owner_id"]) != str(interaction.user.id) and not self.bot.permissions.is_admin(interaction):
            await interaction.response.send_message(embed=error_embed("Permission Denied", "This VPS belongs to another user.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return None
        return vps

    # ------------------------------------------------------------------
    # /deploy
    # ------------------------------------------------------------------

    @app_commands.command(name="deploy", description="Create a new VPS")
    @app_commands.describe(
        os_image="OS image (ubuntu:22.04, ubuntu:24.04, debian:11, debian:12)",
        memory_mb="Memory in MB (default 1024)",
        cpu_cores="CPU cores (default 1.0)",
        disk_mb="Disk in MB (default 10240)",
    )
    async def deploy(self, interaction: discord.Interaction,
                     os_image: Optional[str] = None,
                     memory_mb: Optional[int] = None,
                     cpu_cores: Optional[float] = None,
                     disk_mb: Optional[int] = None):
        cfg = self.bot.cfg
        if self.bot.permissions.is_banned(interaction.user.id):
            await interaction.response.send_message(embed=error_embed("Banned", "You are banned from creating VPS.", brand=cfg.brand_name), ephemeral=True)
            return

        try:
            image = validate_docker_image(os_image or cfg.container_default_os)
            mem = validate_memory_mb(memory_mb or cfg.default_memory_mb, maximum=cfg.max_memory_mb)
            cpu = validate_cpu_cores(cpu_cores or cfg.default_cpu_cores, maximum=cfg.max_cpu_cores)
            disk = validate_disk_mb(disk_mb or cfg.default_disk_mb, maximum=cfg.max_disk_mb)
        except ValidationError as exc:
            await interaction.response.send_message(embed=error_embed("Invalid Input", str(exc), brand=cfg.brand_name), ephemeral=True)
            return

        if self.bot.db.count_user_vps(interaction.user.id) >= cfg.max_vps_per_user:
            await interaction.response.send_message(embed=error_embed("Limit Reached",
                f"You already have {cfg.max_vps_per_user} VPS (max per user).", brand=cfg.brand_name), ephemeral=True)
            return

        if self.bot.db.count_total_vps() >= cfg.max_total_vps:
            await interaction.response.send_message(embed=error_embed("Node Full",
                f"This node has reached its max of {cfg.max_total_vps} VPS.", brand=cfg.brand_name), ephemeral=True)
            return

        await interaction.response.send_message(embed=info_embed("Deploying…",
            f"Creating VPS with {mem}MB RAM, {cpu} CPU, {disk}MB disk. This takes 10–60 seconds.",
            brand=cfg.brand_name))

        vps_id = generate_vps_id()
        try:
            vps_obj = await self.bot.docker.run_vps(
                vps_id=vps_id,
                owner_id=str(interaction.user.id),
                image=image,
                memory_mb=mem,
                cpu_cores=cpu,
                disk_mb=disk,
            )
        except Exception as exc:
            log.exception("VPS creation failed")
            await interaction.followup.send(embed=error_embed("Deploy Failed", str(exc)[:1000], brand=cfg.brand_name))
            return

        # Provision remote access
        vps_dict = vps_obj.to_dict()
        vps_dict["owner_id"] = str(interaction.user.id)
        # Store VPS first so we have a record even if remote provisioning fails
        self.bot.db.upsert_vps(vps_dict)
        self.bot.db.upsert_user(interaction.user.id, interaction.user.name)

        # Provision backends in parallel
        updates: dict = {}
        if cfg.enable_tmate:
            try:
                updates.update(await self.bot.remote_tmate.create(vps_obj.container_id, vps_dict, cfg))
            except Exception as exc:
                log.warning("tmate provisioning failed: %s", exc)
        if cfg.enable_sshx:
            try:
                updates.update(await self.bot.remote_sshx.create(vps_obj.container_id, vps_dict, cfg))
            except Exception as exc:
                log.warning("sshx provisioning failed: %s", exc)
        if cfg.enable_host_ssh:
            try:
                updates.update(await self.bot.remote_host_ssh.create(vps_obj.container_id, vps_dict, cfg))
            except Exception as exc:
                log.warning("host_ssh provisioning failed: %s", exc)
        if updates:
            self.bot.db.update_vps(vps_id, updates)
            vps_dict.update(updates)

        # DM the user with credentials
        try:
            await interaction.user.send(embed=vps_embed(vps_dict, brand=cfg.brand_name, include_credentials=True))
        except discord.Forbidden:
            await interaction.followup.send(embed=warning_embed("DMs Disabled",
                "I couldn't DM you the credentials. Enable DMs from server members to receive them.",
                brand=cfg.brand_name), ephemeral=True)

        await interaction.followup.send(embed=success_embed("Deployed",
            f"VPS `{vps_id}` is running. Check your DMs for connection details.",
            brand=cfg.brand_name))

    # ------------------------------------------------------------------
    # /list
    # ------------------------------------------------------------------

    @app_commands.command(name="list", description="List your VPS instances")
    async def list_vps(self, interaction: discord.Interaction):
        vps_list = self.bot.db.list_user_vps(interaction.user.id)
        if not vps_list:
            await interaction.response.send_message(embed=info_embed("No VPS",
                "You don't have any VPS yet. Use `/deploy` to create one.",
                brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        items = [f"`{v['vps_id']}` — {v['status']} — {v.get('os_image', '?')} — {v.get('memory_mb', '?')}MB" for v in vps_list]
        await interaction.response.send_message(embed=list_embed("Your VPS Instances", items, brand=self.bot.cfg.brand_name))

    # ------------------------------------------------------------------
    # /vps (group)
    # ------------------------------------------------------------------

    group = app_commands.Group(name="vps", description="Manage a single VPS")

    @group.command(name="info", description="Show details for a VPS")
    @app_commands.describe(vps_id="The VPS ID (8-char)")
    async def vps_info(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        await interaction.response.send_message(
            embed=vps_embed(vps, brand=self.bot.cfg.brand_name, include_credentials=self.bot.permissions.is_admin(interaction)),
            view=VPSManagementView(vps_id, owner_id=int(vps["owner_id"]),
                                    is_admin=self.bot.permissions.is_admin(interaction),
                                    brand=self.bot.cfg.brand_name),
        )

    @group.command(name="start", description="Start a stopped VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_start(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        if vps.get("status") == "suspended":
            await interaction.response.send_message(embed=error_embed("Suspended", "Contact an admin to unsuspend.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        res = await self.bot.docker.start(vps["container_id"])
        if res.ok:
            self.bot.db.update_vps(vps_id, {"status": "running"})
            await interaction.followup.send(embed=success_embed("Started", f"VPS `{vps_id}` is now running.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed", res.stderr_text()[:500], brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="stop", description="Stop a running VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_stop(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        await interaction.response.defer(ephemeral=True)
        res = await self.bot.docker.stop(vps["container_id"])
        if res.ok:
            self.bot.db.update_vps(vps_id, {"status": "stopped"})
            await interaction.followup.send(embed=success_embed("Stopped", f"VPS `{vps_id}` is now stopped.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed", res.stderr_text()[:500], brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="restart", description="Restart a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_restart(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        if vps.get("status") == "suspended":
            await interaction.response.send_message(embed=error_embed("Suspended", "Contact an admin to unsuspend.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        res = await self.bot.docker.restart(vps["container_id"])
        if res.ok:
            self.bot.db.increment_restart(vps_id)
            # Re-provision tmate (the SSH session URL changes on restart)
            updates = {}
            if self.bot.cfg.enable_tmate:
                updates.update(await self.bot.remote_tmate.create(vps["container_id"], vps, self.bot.cfg))
            if updates:
                self.bot.db.update_vps(vps_id, updates)
                vps.update(updates)
                try:
                    await interaction.user.send(embed=info_embed("New SSH session", f"VPS `{vps_id}`: `{vps.get('tmate_session', '')}`", brand=self.bot.cfg.brand_name))
                except discord.Forbidden:
                    pass
            await interaction.followup.send(embed=success_embed("Restarted", f"VPS `{vps_id}` has been restarted.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed", res.stderr_text()[:500], brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="delete", description="Delete a VPS (irreversible)")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_delete(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        await interaction.response.defer(ephemeral=True)
        # Revoke remote sessions
        cfg = self.bot.cfg
        if cfg.enable_tmate:
            await self.bot.remote_tmate.revoke(vps["container_id"], vps, cfg)
        if cfg.enable_sshx:
            await self.bot.remote_sshx.revoke(vps["container_id"], vps, cfg)
        if cfg.enable_serveo:
            await self.bot.remote_serveo.revoke(vps["container_id"], vps, cfg)
        if cfg.enable_host_ssh:
            await self.bot.remote_host_ssh.revoke(vps["container_id"], vps, cfg)
        await self.bot.docker.remove(vps["container_id"], force=True)
        self.bot.db.remove_vps(vps_id)
        await interaction.followup.send(embed=success_embed("Deleted", f"VPS `{vps_id}` has been permanently removed.", brand=cfg.brand_name), ephemeral=True)

    @group.command(name="regen-ssh", description="Regenerate SSH session for a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_regen_ssh(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        await interaction.response.defer(ephemeral=True)
        cfg = self.bot.cfg
        updates = {}
        if cfg.enable_tmate:
            await self.bot.remote_tmate.revoke(vps["container_id"], vps, cfg)
            updates.update(await self.bot.remote_tmate.create(vps["container_id"], vps, cfg))
        if cfg.enable_sshx:
            await self.bot.remote_sshx.revoke(vps["container_id"], vps, cfg)
            updates.update(await self.bot.remote_sshx.create(vps["container_id"], vps, cfg))
        if updates:
            self.bot.db.update_vps(vps_id, updates)
            vps.update(updates)
            try:
                await interaction.user.send(embed=vps_embed(vps, brand=cfg.brand_name, include_credentials=True))
            except discord.Forbidden:
                pass
            await interaction.followup.send(embed=success_embed("SSH Regenerated", "Check your DMs for the new credentials.", brand=cfg.brand_name), ephemeral=True)
        else:
            await interaction.followup.send(embed=error_embed("Failed", "No remote backends were able to regenerate.", brand=cfg.brand_name), ephemeral=True)

    @group.command(name="stats", description="Live CPU/RAM stats for a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_stats(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        await interaction.response.defer(ephemeral=True)
        stats = await self.bot.docker.container_stats(vps["container_id"])
        if not stats:
            await interaction.followup.send(embed=error_embed("Stats Unavailable", "Container is not running.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        embed = info_embed(f"VPS `{vps_id}` Stats", brand=self.bot.cfg.brand_name)
        embed.add_field(name="CPU", value=f"{stats.get('cpu_percent', 0):.1f}%", inline=True)
        embed.add_field(name="Memory", value=f"{stats.get('memory_used_mb', 0):.0f} / {stats.get('memory_total_mb', 0):.0f} MB ({stats.get('memory_percent', 0):.1f}%)", inline=True)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @group.command(name="transfer", description="Transfer VPS ownership")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_transfer(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        if str(vps["owner_id"]) != str(interaction.user.id):
            await interaction.response.send_message(embed=error_embed("Not Owner", "Only the VPS owner can transfer it.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        await interaction.response.send_modal(TransferVPSModal(vps_id, brand=self.bot.cfg.brand_name))

    @group.command(name="shell", description="Show shell connection options")
    @app_commands.describe(vps_id="The VPS ID")
    async def vps_shell(self, interaction: discord.Interaction, vps_id: str):
        vps = await self._resolve_vps(interaction, vps_id)
        if not vps:
            return
        cfg = self.bot.cfg
        lines = []
        if vps.get("tmate_session"):
            lines.append(f"**tmate:** `{vps['tmate_session']}`")
        if vps.get("sshx_session"):
            lines.append(f"**sshx:** <{vps['sshx_session']}>")
        if vps.get("host_ssh_command"):
            lines.append(f"**Host SSH:** `{vps['host_ssh_command']}`")
        if not lines:
            lines.append("No remote sessions provisioned. Use `/vps regen-ssh` to provision.")
        await interaction.response.send_message(embed=info_embed(
            f"VPS `{vps_id}` Shell", "\n".join(lines), brand=cfg.brand_name), ephemeral=True)


async def setup(bot):
    await bot.add_cog(UserCommands(bot))
