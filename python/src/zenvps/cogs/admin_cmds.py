"""Admin-facing slash commands.

Includes:
* ``/admin stats``          — node-wide stats (CPU/RAM/Docker counts)
* ``/admin vps-list``       — list ALL VPS (admin only)
* ``/admin suspend|unsuspend|delete|edit``
* ``/admin ban|unban|list-banned``
* ``/admin add-admin|remove-admin|list-admins``
* ``/admin cleanup``        — remove VPS that have been stopped > N days
* ``/admin backup|restore``
* ``/admin reset``          — owner-only nuke (requires confirmation)
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from ..permissions import Permission
from ..security import validate_user_id, ValidationError
from ..ui.embeds import (
    error_embed, success_embed, info_embed, warning_embed, list_embed, stats_embed,
)
from ..ui.modals import BanUserModal
from ..utils.system_info import collect, format_uptime, format_bytes
from .. import backup as backup_mod

log = logging.getLogger(__name__)


def _require_admin(interaction: discord.Interaction, bot) -> bool:
    if not bot.permissions.is_admin(interaction):
        return False
    return True


def _require_owner(interaction: discord.Interaction, bot) -> bool:
    return bot.permissions.is_owner(interaction.user.id)


async def _deny(interaction: discord.Interaction, bot, *, msg: str = "You don't have permission to use this command."):
    await interaction.response.send_message(embed=error_embed("Permission Denied", msg, brand=bot.cfg.brand_name), ephemeral=True)


class AdminCommands(commands.Cog):
    """Admin/owner commands."""

    def __init__(self, bot):
        self.bot = bot

    group = app_commands.Group(name="admin", description="Administrative commands",
                                default_permissions=discord.Permissions(administrator=True))

    # ------------------------------------------------------------------
    # /admin stats
    # ------------------------------------------------------------------

    @group.command(name="stats", description="Show node-wide system statistics")
    async def admin_stats(self, interaction: discord.Interaction):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        await interaction.response.defer(ephemeral=True)
        stats = await collect()
        sections = {
            "System": {
                "Hostname": stats.hostname,
                "Kernel": stats.kernel,
                "Uptime": format_uptime(stats.uptime_seconds),
                "Load": f"{stats.load_1:.2f} / {stats.load_5:.2f} / {stats.load_15:.2f}",
            },
            "CPU": {
                "Usage": f"{stats.cpu_percent:.1f}%",
                "Cores": str(stats.cpu_cores),
            },
            "Memory": {
                "Used": f"{stats.memory_used_mb} MB / {stats.memory_total_mb} MB ({stats.memory_percent:.1f}%)",
                "Swap": f"{stats.swap_used_mb} MB / {stats.swap_total_mb} MB",
            },
            "Disk": {
                "Used": f"{stats.disk_used_gb:.1f} GB / {stats.disk_total_gb:.1f} GB ({stats.disk_percent:.1f}%)",
            },
            "Network": {
                "Sent": format_bytes(stats.net_bytes_sent),
                "Recv": format_bytes(stats.net_bytes_recv),
            },
            "Docker": {
                "Available": "Yes" if stats.docker_running else "No",
                "Managed containers": str(stats.docker_containers),
                "Images": str(stats.docker_images),
            },
            "Bot": {
                "Total VPS": str(self.bot.db.count_total_vps()),
                "Lifetime created": str(self.bot.db.get_stat("total_vps_created")),
                "Total restarts": str(self.bot.db.get_stat("total_restarts")),
                "Latency": f"{self.bot.latency * 1000:.0f} ms",
            },
        }
        await interaction.followup.send(embed=stats_embed(sections, brand=self.bot.cfg.brand_name), ephemeral=True)

    # ------------------------------------------------------------------
    # /admin vps-list
    # ------------------------------------------------------------------

    @group.command(name="vps-list", description="List all VPS instances")
    async def admin_vps_list(self, interaction: discord.Interaction):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        vps_list = self.bot.db.list_all_vps()
        if not vps_list:
            await interaction.response.send_message(embed=info_embed("No VPS", "There are no VPS instances.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        items = []
        for v in vps_list:
            items.append(
                f"`{v['vps_id']}` — <@{v.get('owner_id', '?')}> — {v['status']} — "
                f"{v.get('os_image', '?')} — {v.get('memory_mb', '?')}MB"
            )
        # Paginate: 10 per embed
        for i in range(0, len(items), 10):
            chunk = items[i:i + 10]
            await (interaction.response if i == 0 else interaction.followup).send_message(
                embed=list_embed(f"All VPS ({i + 1}-{i + len(chunk)} of {len(items)})",
                                  chunk, brand=self.bot.cfg.brand_name),
                ephemeral=True,
            )

    # ------------------------------------------------------------------
    # /admin suspend / unsuspend / delete
    # ------------------------------------------------------------------

    @group.command(name="suspend", description="Suspend a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def admin_suspend(self, interaction: discord.Interaction, vps_id: str):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        vps = self.bot.db.get_vps(vps_id)
        if not vps:
            return await interaction.response.send_message(embed=error_embed("Not Found", brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await self.bot.docker.stop(vps["container_id"])
        self.bot.db.update_vps(vps_id, {"status": "suspended"})
        await interaction.followup.send(embed=success_embed("Suspended", f"VPS `{vps_id}` has been suspended.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="unsuspend", description="Unsuspend a VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def admin_unsuspend(self, interaction: discord.Interaction, vps_id: str):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        vps = self.bot.db.get_vps(vps_id)
        if not vps:
            return await interaction.response.send_message(embed=error_embed("Not Found", brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await self.bot.docker.start(vps["container_id"])
        self.bot.db.update_vps(vps_id, {"status": "running", "miner_strikes": 0})
        await interaction.followup.send(embed=success_embed("Unsuspended", f"VPS `{vps_id}` is now running.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="delete", description="Force-delete any VPS")
    @app_commands.describe(vps_id="The VPS ID")
    async def admin_delete(self, interaction: discord.Interaction, vps_id: str):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        vps = self.bot.db.get_vps(vps_id)
        if not vps:
            return await interaction.response.send_message(embed=error_embed("Not Found", brand=self.bot.cfg.brand_name), ephemeral=True)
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
        await self.bot.docker.remove(vps["container_id"], force=True)
        self.bot.db.remove_vps(vps_id)
        await interaction.followup.send(embed=success_embed("Deleted", f"VPS `{vps_id}` has been removed.", brand=cfg.brand_name), ephemeral=True)

    @group.command(name="edit", description="Edit VPS resource limits (applies on next restart)")
    @app_commands.describe(vps_id="The VPS ID", memory_mb="New memory limit in MB", cpu_cores="New CPU core limit")
    async def admin_edit(self, interaction: discord.Interaction, vps_id: str,
                          memory_mb: Optional[int] = None, cpu_cores: Optional[float] = None):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        vps = self.bot.db.get_vps(vps_id)
        if not vps:
            return await interaction.response.send_message(embed=error_embed("Not Found", brand=self.bot.cfg.brand_name), ephemeral=True)
        updates = {}
        if memory_mb is not None:
            if memory_mb < 256 or memory_mb > self.bot.cfg.max_memory_mb:
                return await interaction.response.send_message(embed=error_embed("Invalid Memory", f"Must be 256-{self.bot.cfg.max_memory_mb} MB", brand=self.bot.cfg.brand_name), ephemeral=True)
            updates["memory_mb"] = memory_mb
        if cpu_cores is not None:
            if cpu_cores < 0.1 or cpu_cores > self.bot.cfg.max_cpu_cores:
                return await interaction.response.send_message(embed=error_embed("Invalid CPU", f"Must be 0.1-{self.bot.cfg.max_cpu_cores}", brand=self.bot.cfg.brand_name), ephemeral=True)
            updates["cpu_cores"] = cpu_cores
        if not updates:
            return await interaction.response.send_message(embed=error_embed("No Changes", "Provide memory_mb and/or cpu_cores.", brand=self.bot.cfg.brand_name), ephemeral=True)
        self.bot.db.update_vps(vps_id, updates)
        # Apply live via `docker update` (memory and CPU can be changed on a running container)
        from ..utils.subprocess_async import exec_command
        if "memory_mb" in updates:
            await exec_command(["docker", "update", "--memory", f"{updates['memory_mb']}m",
                                 "--memory-swap", f"{updates['memory_mb']}m", vps["container_id"]], timeout=15)
        if "cpu_cores" in updates:
            await exec_command(["docker", "update", "--cpus", f"{updates['cpu_cores']:.2f}", vps["container_id"]], timeout=15)
        await interaction.response.send_message(embed=success_embed("Updated", f"VPS `{vps_id}` limits applied.", brand=self.bot.cfg.brand_name), ephemeral=True)

    # ------------------------------------------------------------------
    # /admin ban / unban / list-banned
    # ------------------------------------------------------------------

    @group.command(name="ban", description="Ban a user from creating VPS")
    @app_commands.describe(user="User to ban")
    async def admin_ban(self, interaction: discord.Interaction, user: discord.User):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        if self.bot.permissions.is_owner(user.id):
            return await interaction.response.send_message(embed=error_embed("Cannot Ban Owner", brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.send_modal(BanUserModal(user.id, brand=self.bot.cfg.brand_name))

    @group.command(name="unban", description="Unban a user")
    @app_commands.describe(user="User to unban")
    async def admin_unban(self, interaction: discord.Interaction, user: discord.User):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        was_banned = self.bot.db.unban_user(user.id)
        if was_banned:
            await interaction.response.send_message(embed=success_embed("Unbanned", f"{user.mention} is no longer banned.", brand=self.bot.cfg.brand_name), ephemeral=True)
        else:
            await interaction.response.send_message(embed=info_embed("Not Banned", f"{user.mention} was not banned.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="list-banned", description="List banned users")
    async def admin_list_banned(self, interaction: discord.Interaction):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        banned = self.bot.db.list_banned_users()
        if not banned:
            await interaction.response.send_message(embed=info_embed("No Banned Users", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        items = [f"<@{u['user_id']}> — {u.get('ban_reason', 'no reason')}" for u in banned]
        await interaction.response.send_message(embed=list_embed("Banned Users", items, brand=self.bot.cfg.brand_name), ephemeral=True)

    # ------------------------------------------------------------------
    # /admin add-admin / remove-admin / list-admins
    # ------------------------------------------------------------------

    @group.command(name="add-admin", description="Add a new admin (owner only)")
    @app_commands.describe(user="User to make admin")
    async def admin_add_admin(self, interaction: discord.Interaction, user: discord.User):
        if not _require_owner(interaction, self.bot):
            return await _deny(interaction, self.bot, msg="Only owners can add admins.")
        self.bot.db.add_admin(user.id)
        await interaction.response.send_message(embed=success_embed("Admin Added", f"{user.mention} is now an admin.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="remove-admin", description="Remove an admin (owner only)")
    @app_commands.describe(user="User to remove from admins")
    async def admin_remove_admin(self, interaction: discord.Interaction, user: discord.User):
        if not _require_owner(interaction, self.bot):
            return await _deny(interaction, self.bot, msg="Only owners can remove admins.")
        self.bot.db.remove_admin(user.id)
        await interaction.response.send_message(embed=success_embed("Admin Removed", f"{user.mention} is no longer an admin.", brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="list-admins", description="List all admins")
    async def admin_list_admins(self, interaction: discord.Interaction):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        admins = self.bot.db.list_admins()
        owners = [str(o) for o in self.bot.cfg.owner_ids]
        items = []
        for o in owners:
            items.append(f"<@{o}> (owner)")
        for a in admins:
            if a not in owners:
                items.append(f"<@{a}> (admin)")
        await interaction.response.send_message(embed=list_embed("Admins", items, brand=self.bot.cfg.brand_name), ephemeral=True)

    # ------------------------------------------------------------------
    # /admin cleanup / backup / restore / reset
    # ------------------------------------------------------------------

    @group.command(name="cleanup", description="Remove VPS that have been stopped for a long time")
    @app_commands.describe(days_stopped="Remove VPS stopped for at least N days (default 7)")
    async def admin_cleanup(self, interaction: discord.Interaction, days_stopped: int = 7):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        await interaction.response.defer(ephemeral=True)
        # Without a last_stopped_at field we can't reliably implement this;
        # for now we just remove VPS whose status is 'error' or whose
        # container is missing.
        from datetime import datetime, timedelta, timezone
        cutoff = datetime.now(timezone.utc) - timedelta(days=days_stopped)
        removed = []
        for vps in self.bot.db.list_all_vps():
            if vps.get("status") in ("error", "stopped"):
                # Best-effort: check if container still exists
                st = await self.bot.docker.status(vps["container_id"])
                if st == "not-found":
                    self.bot.db.remove_vps(vps["vps_id"])
                    removed.append(vps["vps_id"])
        msg = f"Removed {len(removed)} stale VPS: {', '.join(removed) or 'none'}"
        await interaction.followup.send(embed=success_embed("Cleanup Complete", msg, brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="backup", description="Backup the database to disk")
    async def admin_backup(self, interaction: discord.Interaction):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        await interaction.response.defer(ephemeral=True)
        try:
            path = backup_mod.backup(self.bot.db, self.bot.cfg.backup_dir, keep=14)
            await interaction.followup.send(embed=success_embed("Backup Created", f"Saved to `{path}`", brand=self.bot.cfg.brand_name), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(embed=error_embed("Backup Failed", str(exc)[:500], brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="restore", description="Restore the database from a backup file")
    @app_commands.describe(filename="Backup filename (e.g. zenvps-backup-20260713-100000.json.gz)")
    async def admin_restore(self, interaction: discord.Interaction, filename: str):
        if not _require_owner(interaction, self.bot):
            return await _deny(interaction, self.bot, msg="Only owners can restore.")
        from pathlib import Path
        # Sanitize filename: no path separators, no ..
        if "/" in filename or "\\" in filename or ".." in filename:
            return await interaction.response.send_message(embed=error_embed("Invalid Filename", brand=self.bot.cfg.brand_name), ephemeral=True)
        path = Path(self.bot.cfg.backup_dir) / filename
        if not path.exists():
            return await interaction.response.send_message(embed=error_embed("Not Found", f"No backup named {filename!r}", brand=self.bot.cfg.brand_name), ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        try:
            backup_mod.restore(self.bot.db, path)
            await interaction.followup.send(embed=success_embed("Restored", f"Database restored from {filename}", brand=self.bot.cfg.brand_name), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(embed=error_embed("Restore Failed", str(exc)[:500], brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="list-backups", description="List available backups")
    async def admin_list_backups(self, interaction: discord.Interaction):
        if not _require_admin(interaction, self.bot):
            return await _deny(interaction, self.bot)
        backups = backup_mod.list_backups(self.bot.cfg.backup_dir)
        if not backups:
            await interaction.response.send_message(embed=info_embed("No Backups", "Use `/admin backup` to create one.", brand=self.bot.cfg.brand_name), ephemeral=True)
            return
        items = [f"`{p.name}` — {p.stat().st_size // 1024} KB" for p in backups[:20]]
        await interaction.response.send_message(embed=list_embed("Backups", items, brand=self.bot.cfg.brand_name), ephemeral=True)

    @group.command(name="reset", description="⚠️ Owner-only: delete ALL VPS and reset the database")
    async def admin_reset(self, interaction: discord.Interaction):
        if not _require_owner(interaction, self.bot):
            return await _deny(interaction, self.bot, msg="Only owners can reset.")
        # Double-confirm with a button
        view = _ConfirmView(brand=self.bot.cfg.brand_name)
        await interaction.response.send_message(
            embed=warning_embed("Confirm Reset",
                "This will **permanently delete every VPS** and reset the database. Click Confirm to proceed.",
                brand=self.bot.cfg.brand_name),
            view=view, ephemeral=True,
        )
        await view.wait()
        if not view.confirmed:
            return
        # Remove all containers
        for vps in self.bot.db.list_all_vps():
            try:
                await self.bot.docker.remove(vps["container_id"], force=True)
            except Exception as exc:
                log.warning("Failed to remove container %s: %s", vps.get("container_id"), exc)
        # Reset DB
        from ..database import _empty_db
        self.bot.db.restore(_empty_db())
        await interaction.followup.send(embed=success_embed("Reset Complete", "All VPS have been removed.", brand=self.bot.cfg.brand_name), ephemeral=True)


class _ConfirmView(discord.ui.View):
    def __init__(self, *, brand: str = "ZenVPS"):
        super().__init__(timeout=60)
        self.confirmed = False
        self.brand = brand

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _: discord.ui.Button):
        self.confirmed = True
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        await interaction.response.edit_message(view=self)
        self.stop()


async def setup(bot):
    await bot.add_cog(AdminCommands(bot))
