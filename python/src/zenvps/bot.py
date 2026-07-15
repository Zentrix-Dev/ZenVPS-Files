"""Main bot class.

Wires together: Config, Database, DockerManager, the four remote-access
backends, the anti-abuse monitor, the watchdog, and the cogs.

On startup we:

1. Load configuration (validates immediately, exits on missing token)
2. Initialize logging
3. Open / create the database
4. Probe Docker
5. Sync slash commands (global or guild-scoped)
6. Start the anti-abuse monitor + watchdog
7. Reconnect any VPS containers that were running before a restart
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from pathlib import Path
from typing import Optional

import discord
from discord.ext import commands

from .anti_abuse import AntiAbuseMonitor
from .config import Config, load_config
from .database import Database
from .docker_mgr import DockerManager
from .logger import setup_logging, audit, security
from .permissions import PermissionChecker
from .remote import TmateBackend, SshxBackend, ServeoBackend, HostSshBackend
from .watchdog import Watchdog

log = logging.getLogger(__name__)


class VPSBot(commands.Bot):
    """The main bot class.

    All subsystems are exposed as attributes (``self.db``, ``self.docker``,
    ``self.remote_tmate``, etc.) so that cogs can access them via
    ``self.bot.<name>``.  Cogs must NEVER reach into module-level globals
    for these.
    """

    def __init__(self, cfg: Config):
        intents = discord.Intents.default()
        # message_content is NOT needed for slash commands
        intents.message_content = False
        intents.members = False  # set True only if you need member lookups
        super().__init__(
            command_prefix="!",  # we don't use prefix commands; slash only
            intents=intents,
            help_command=None,
            reconnect=cfg.auto_reconnect,
        )
        self.cfg = cfg
        self.db: Optional[Database] = None
        self.docker: Optional[DockerManager] = None
        self.permissions: Optional[PermissionChecker] = None
        self.remote_tmate = TmateBackend
        self.remote_sshx = SshxBackend
        self.remote_serveo = ServeoBackend
        self.remote_host_ssh = HostSshBackend
        self.anti_abuse: Optional[AntiAbuseMonitor] = None
        self.watchdog: Optional[Watchdog] = None
        self._started_at = 0

    @property
    def started_at(self) -> float:
        return self._started_at

    async def setup_hook(self) -> None:
        """Async init: load cogs, sync commands, start background tasks."""
        # Initialize subsystems
        self.db = Database(self.cfg.data_dir / "zenvps.json")
        self.docker = DockerManager(self.cfg)
        banned = (u["user_id"] for u in self.db.list_banned_users())
        self.permissions = PermissionChecker(
            owner_ids=self.cfg.owner_ids,
            admin_ids=self.cfg.admin_ids | set(int(a) for a in self.db.list_admins()),
            admin_role_ids=self.cfg.admin_role_ids,
            banned_user_ids=banned,
        )

        # Load cogs
        for ext in (
            "zenvps.cogs.user_cmds",
            "zenvps.cogs.admin_cmds",
            "zenvps.cogs.remote_cmds",
            "zenvps.cogs.meta_cmds",
        ):
            try:
                await self.load_extension(ext)
                log.info("Loaded extension %s", ext)
            except Exception as exc:
                log.exception("Failed to load %s: %s", ext, exc)

        # Probe Docker
        if not await self.docker.ping():
            log.error("Docker daemon is not reachable. VPS commands will fail until Docker is started.")
            security("Docker daemon unreachable at startup")

        # Sync slash commands
        try:
            if self.cfg.guild_id:
                guild = discord.Object(id=self.cfg.guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Synced %d commands to guild %d", len(synced), self.cfg.guild_id)
            else:
                synced = await self.tree.sync()
                log.info("Synced %d commands globally", len(synced))
        except Exception as exc:
            log.exception("Slash command sync failed: %s", exc)

        # Start background monitors
        self.anti_abuse = AntiAbuseMonitor(self.cfg, self.db, self.docker, bot=self)
        await self.anti_abuse.start()
        self.watchdog = Watchdog(self.cfg, self, self.docker)
        await self.watchdog.start()

        # Reconnect any VPS that were running before the restart
        await self._reconnect_vps()

    async def _reconnect_vps(self) -> None:
        """For each VPS marked as 'running', verify the container is up."""
        assert self.db is not None and self.docker is not None
        for vps in self.db.list_all_vps():
            if vps.get("status") != "running":
                continue
            cid = vps.get("container_id")
            if not cid:
                continue
            try:
                st = await self.docker.status(cid)
                if st == "not-found":
                    log.warning("Container for VPS %s is gone; marking error", vps["vps_id"])
                    self.db.update_vps(vps["vps_id"], {"status": "error"})
                elif st != "running":
                    log.info("Restarting container for VPS %s", vps["vps_id"])
                    await self.docker.start(cid)
            except Exception as exc:
                log.warning("Reconnect check failed for %s: %s", vps["vps_id"], exc)

    async def on_ready(self) -> None:
        self._started_at = discord.utils.utcnow().timestamp()
        log.info("Logged in as %s (id=%s)", self.user, self.user.id if self.user else "?")
        audit("bot_started", user=str(self.user), guilds=len(self.guilds))
        try:
            await self.change_presence(
                activity=discord.Activity(
                    type=discord.ActivityType.watching,
                    name=self.cfg.status_text,
                )
            )
        except Exception as exc:
            log.warning("Failed to set presence: %s", exc)

    async def on_command_error(self, ctx, error) -> None:
        # Suppress noisy "command not found" since we don't use prefix commands
        if isinstance(error, commands.CommandNotFound):
            return
        log.error("Command error: %s", error)

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        from .ui.embeds import error_embed
        log.error("App command error: %s", error)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=error_embed("Error", str(error)[:500], brand=self.cfg.brand_name), ephemeral=True)
            else:
                await interaction.response.send_message(embed=error_embed("Error", str(error)[:500], brand=self.cfg.brand_name), ephemeral=True)
        except Exception:
            pass

    async def close(self) -> None:
        log.info("Shutting down…")
        if self.anti_abuse:
            await self.anti_abuse.stop()
        if self.watchdog:
            await self.watchdog.stop()
        audit("bot_stopped")
        await super().close()


from discord import app_commands  # noqa: E402 — needed for the type hint above
