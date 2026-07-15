"""Meta commands: /ping, /help, /health, /version, /about."""

from __future__ import annotations

import logging
import platform
import sys
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from ..ui.embeds import info_embed, success_embed

log = logging.getLogger(__name__)

__version__ = "1.0.0"


class MetaCommands(commands.Cog):
    """Meta / utility commands."""

    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="ping", description="Check the bot's latency")
    async def ping(self, interaction: discord.Interaction):
        latency_ms = round(self.bot.latency * 1000)
        # Color-code by latency
        if latency_ms < 100:
            color = 0x2ECC71  # green
            emoji = "🟢"
        elif latency_ms < 300:
            color = 0xF1C40F  # yellow
            emoji = "🟡"
        else:
            color = 0xE74C3C  # red
            emoji = "🔴"
        embed = discord.Embed(title=f"{emoji} Pong!", description=f"Latency: **{latency_ms} ms**", color=color)
        embed.set_footer(text=f"{self.bot.cfg.brand_name}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="help", description="Show available commands")
    async def help_cmd(self, interaction: discord.Interaction):
        is_admin = self.bot.permissions.is_admin(interaction)
        is_owner = self.bot.permissions.is_owner(interaction.user.id)
        embed = info_embed(f"{self.bot.cfg.brand_name} — Help", brand=self.bot.cfg.brand_name)
        embed.add_field(name="User Commands", value=(
            "`/deploy` — Create a new VPS\n"
            "`/list` — List your VPS\n"
            "`/vps info <id>` — Show VPS details\n"
            "`/vps start|stop|restart|delete <id>` — Lifecycle\n"
            "`/vps regen-ssh <id>` — New SSH session\n"
            "`/vps stats <id>` — Live CPU/RAM\n"
            "`/vps transfer <id>` — Transfer ownership\n"
            "`/vps shell <id>` — Show all shell options\n"
            "`/ssh tmate|sshx|host <id>` — Provision remote session\n"
            "`/ssh serveo-http|serveo-tcp <id> <port>` — Port forwarding\n"
            "`/ssh revoke <id>` — Kill all remote sessions\n"
        ), inline=False)
        if is_admin:
            embed.add_field(name="Admin Commands", value=(
                "`/admin stats` — System statistics\n"
                "`/admin vps-list` — List all VPS\n"
                "`/admin suspend|unsuspend|delete|edit <id>` — Manage any VPS\n"
                "`/admin ban|unban|list-banned <user>` — User bans\n"
                "`/admin cleanup [days]` — Remove stale VPS\n"
                "`/admin backup|restore|list-backups` — Data management\n"
                "`/admin list-admins` — Show admin team\n"
            ), inline=False)
        if is_owner:
            embed.add_field(name="Owner Commands", value=(
                "`/admin add-admin|remove-admin <user>` — Manage admins\n"
                "`/admin reset` — ⚠️ Delete ALL VPS and reset DB\n"
            ), inline=False)
        embed.add_field(name="Meta", value=(
            "`/ping` — Latency\n"
            "`/health` — Health summary\n"
            "`/version` — Bot version\n"
            "`/about` — Project info\n"
        ), inline=False)
        if self.bot.cfg.support_discord_invite:
            embed.add_field(name="Support Server", value=f"[Join our Discord]({self.bot.cfg.support_discord_invite})", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="health", description="Show health summary")
    async def health(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        from ..utils.system_info import collect
        stats = await collect()
        embed = info_embed("Health", brand=self.bot.cfg.brand_name)
        # Discord
        latency = self.bot.latency * 1000
        embed.add_field(name="Discord", value=f"{'✅' if latency < 1000 else '⚠️'} {latency:.0f} ms", inline=True)
        # Docker
        embed.add_field(name="Docker", value=f"{'✅' if stats.docker_running else '❌'} {'reachable' if stats.docker_running else 'unreachable'}", inline=True)
        # Disk
        embed.add_field(name="Disk", value=f"{'✅' if stats.disk_percent < 85 else '⚠️'} {stats.disk_percent:.1f}%", inline=True)
        # Memory
        embed.add_field(name="Memory", value=f"{'✅' if stats.memory_percent < 85 else '⚠️'} {stats.memory_percent:.1f}%", inline=True)
        # Load
        embed.add_field(name="Load", value=f"{'✅' if stats.load_5 < stats.cpu_cores else '⚠️'} {stats.load_5:.2f}", inline=True)
        # VPS count
        embed.add_field(name="VPS", value=f"📦 {self.bot.db.count_total_vps()} / {self.bot.cfg.max_total_vps}", inline=True)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="version", description="Show bot version")
    async def version(self, interaction: discord.Interaction):
        embed = info_embed("Version", brand=self.bot.cfg.brand_name)
        embed.add_field(name="Bot", value=f"`{__version__}`", inline=True)
        embed.add_field(name="Python", value=f"`{platform.python_version()}`", inline=True)
        embed.add_field(name="discord.py", value=f"`{discord.__version__}`", inline=True)
        embed.add_field(name="Platform", value=f"`{platform.system()} {platform.machine()}`", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="about", description="About this bot")
    async def about(self, interaction: discord.Interaction):
        cfg = self.bot.cfg
        embed = info_embed(f"About {cfg.brand_name}", brand=cfg.brand_name)
        embed.description = (
            f"**{cfg.brand_name}** is a hardened Discord bot for "
            "managing VPS containers via Docker.\n\n"
            "• Modular Python architecture\n"
            "• JSON database with file locking\n"
            "• tmate / SSHX / serveo / host-SSH backends\n"
            "• Drop-caps container isolation\n"
            "• 4-layer anti-abuse protection\n"
            "• systemd + watchdog + logrotate\n"
        )
        embed.add_field(name="Source", value="See the project repository for the full source code.", inline=False)
        embed.add_field(name="Author", value="Made by [ZentrixDev](https://github.com/ZentrixDev)", inline=False)
        if cfg.support_discord_invite:
            embed.add_field(name="Support Server", value=f"[Join our Discord]({cfg.support_discord_invite})", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(MetaCommands(bot))
