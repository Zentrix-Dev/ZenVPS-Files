"""Embed builders.

A single source of truth for the look-and-feel of every bot message.
All embeds use the configured brand color and include the brand name in
the footer for consistency.
"""

from __future__ import annotations

from typing import List, Optional

import discord


def _brand_footer(brand: str) -> str:
    return f"{brand} • {discord.utils.utcnow().strftime('%Y-%m-%d %H:%M UTC')}"


def success_embed(title: str, description: str = "", *, brand: str = "ZenVPS",
                  color: int = 0x2ECC71) -> discord.Embed:
    e = discord.Embed(title=f"✅ {title}", description=description, color=color)
    e.set_footer(text=_brand_footer(brand))
    return e


def error_embed(title: str, description: str = "", *, brand: str = "ZenVPS",
                color: int = 0xE74C3C) -> discord.Embed:
    e = discord.Embed(title=f"❌ {title}", description=description, color=color)
    e.set_footer(text=_brand_footer(brand))
    return e


def warning_embed(title: str, description: str = "", *, brand: str = "ZenVPS",
                  color: int = 0xF1C40F) -> discord.Embed:
    e = discord.Embed(title=f"⚠️ {title}", description=description, color=color)
    e.set_footer(text=_brand_footer(brand))
    return e


def info_embed(title: str, description: str = "", *, brand: str = "ZenVPS",
               color: int = 0x3498DB) -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=color)
    e.set_footer(text=_brand_footer(brand))
    return e


def vps_embed(vps: dict, *, brand: str = "ZenVPS", color: int = 0x5865F2,
              include_credentials: bool = False) -> discord.Embed:
    """Build an embed summarizing a single VPS."""
    status = vps.get("status", "unknown")
    emoji = {"running": "🟢", "stopped": "🔴", "suspended": "🚫",
             "creating": "🟡", "error": "⚠️"}.get(status, "❓")
    e = discord.Embed(
        title=f"{emoji} VPS `{vps.get('vps_id', '?')}`",
        color=color,
    )
    e.add_field(name="Status", value=status.title(), inline=True)
    e.add_field(name="OS", value=vps.get("os_image", "unknown"), inline=True)
    e.add_field(name="Created", value=vps.get("created_at", "?"), inline=True)
    e.add_field(name="Memory", value=f"{vps.get('memory_mb', '?')} MB", inline=True)
    e.add_field(name="CPU", value=f"{vps.get('cpu_cores', '?')} cores", inline=True)
    e.add_field(name="Disk", value=f"{vps.get('disk_mb', '?')} MB", inline=True)
    if vps.get("restart_count"):
        e.add_field(name="Restarts", value=str(vps["restart_count"]), inline=True)

    if include_credentials:
        # Use spoiler tags so credentials aren't visible at a glance
        creds = []
        if vps.get("username"):
            creds.append(f"**User:** `{vps['username']}`")
        if vps.get("ssh_password"):
            creds.append(f"**Password:** `||{vps['ssh_password']}||`")
        if vps.get("tmate_session"):
            creds.append(f"**tmate:** `{vps['tmate_session']}`")
        if vps.get("sshx_session"):
            creds.append(f"**sshx:** <{vps['sshx_session']}>")
        if vps.get("host_ssh_command"):
            creds.append(f"**Host SSH:** `{vps['host_ssh_command']}`")
        if creds:
            e.add_field(name="Access", value="\n".join(creds), inline=False)

    e.set_footer(text=_brand_footer(brand))
    return e


def list_embed(title: str, items: List[str], *, brand: str = "ZenVPS",
               color: int = 0x5865F2, empty: str = "Nothing to show.") -> discord.Embed:
    e = discord.Embed(title=title, color=color)
    e.description = "\n".join(items) if items else empty
    e.set_footer(text=_brand_footer(brand))
    return e


def stats_embed(stats: dict, *, brand: str = "ZenVPS",
                color: int = 0x9B59B6) -> discord.Embed:
    e = discord.Embed(title="📊 System Statistics", color=color)
    for section, items in stats.items():
        if isinstance(items, dict):
            text = "\n".join(f"`{k}`: {v}" for k, v in items.items())
        elif isinstance(items, list):
            text = "\n".join(items)
        else:
            text = str(items)
        if text:
            e.add_field(name=section, value=text[:1024], inline=False)
    e.set_footer(text=_brand_footer(brand))
    return e
