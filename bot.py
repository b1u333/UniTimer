# bot2.py
import discord
from discord.ext import commands, tasks
import json
import os
import shutil
import asyncio
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from pathlib import Path

# --- CONFIG ---
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
CONFIG_FILE = "config.json"
BOSSES_FILE = "bosses.json"
UTC8 = timezone(timedelta(hours=8))

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# In-memory
CONFIG = {}
BOSSES = {}
spawn_times = {}

# Helpers for embed protection
bot_deleting = set()
bot.protect_embeds = True


# --- FILE IO ---
def save_config():
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(CONFIG, f, indent=4)
    except Exception as e:
        print(f"⚠️ Failed to save config: {e}")


def load_config():
    global CONFIG
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                CONFIG = json.load(f)
        else:
            CONFIG = {}
            save_config()
    except Exception as e:
        print(f"⚠️ Failed to load config: {e}")
        CONFIG = {}
        save_config()


def save_bosses():
    try:
        with open(BOSSES_FILE, "w", encoding="utf-8") as f:
            json.dump(BOSSES, f, indent=4)
    except Exception as e:
        print(f"⚠️ Failed to save bosses: {e}")


def load_bosses():
    global BOSSES
    try:
        if os.path.exists(BOSSES_FILE):
            with open(BOSSES_FILE, "r", encoding="utf-8") as f:
                BOSSES = json.load(f)
        else:
            BOSSES = {}
            save_bosses()
    except Exception as e:
        print(f"⚠️ Failed to load bosses: {e}")
        BOSSES = {}
        save_bosses()


# --- AUTO BACKUP ---
def auto_backup():
    try:
        Path("backups").mkdir(exist_ok=True)
        timestamp = datetime.now(UTC8).strftime("%Y-%m-%d_%H-%M")
        if os.path.exists(BOSSES_FILE):
            shutil.copy(BOSSES_FILE, f"backups/bosses_backup_{timestamp}.json")
        if os.path.exists(CONFIG_FILE):
            shutil.copy(CONFIG_FILE, f"backups/config_backup_{timestamp}.json")
        print(f"💾 Auto-backup created at {timestamp}")
    except Exception as e:
        print(f"⚠️ Auto-backup failed: {e}")


# --- SPAWN CALCS ---
def rebuild_spawn_times():
    now = datetime.now(UTC8)
    spawn_times.clear()
    for boss, data in BOSSES.items():
        try:
            if data["type"] == "respawn":
                if data.get("last_killed"):
                    try:
                        last_kill = datetime.strptime(data["last_killed"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC8)
                        spawn_times[boss] = last_kill + timedelta(hours=data["hours"])
                    except Exception:
                        spawn_times[boss] = now + timedelta(hours=data["hours"])
                else:
                    spawn_times[boss] = now + timedelta(hours=data["hours"])
            elif data["type"] == "weekly":
                for sched in data.get("schedule", []):
                    day = sched["day"].capitalize()
                    t = datetime.strptime(sched["time"], "%H:%M").time()
                    days_map = {
                        "Monday": 0, "Tuesday": 1, "Wednesday": 2,
                        "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6
                    }
                    target_day = days_map.get(day, None)
                    if target_day is None:
                        continue
                    days_ahead = (target_day - now.weekday()) % 7
                    candidate = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0) + timedelta(days=days_ahead)
                    if candidate <= now:
                        candidate += timedelta(days=7)
                    if boss not in spawn_times or candidate < spawn_times[boss]:
                        spawn_times[boss] = candidate
        except Exception as e:
            print(f"⚠️ Error calculating spawn for {boss}: {e}")


def format_timedelta(td):
    seconds = int(td.total_seconds())
    d, seconds = divmod(seconds, 86400)
    h, seconds = divmod(seconds, 3600)
    m, s = divmod(seconds, 60)
    parts = []
    if d > 0: parts.append(f"{d}d")
    if h > 0: parts.append(f"{h}h")
    if m > 0: parts.append(f"{m}m")
    if s > 0 or not parts: parts.append(f"{s}s")
    return " ".join(parts)


# --- EMBEDS ---
def create_embed():
    now = datetime.now(UTC8)
    embed = discord.Embed(
        title="🕒 Upcoming Boss Spawns",
        description="Shows absolute spawn date/time and how long until each spawn. (Live message — updates automatically)",
        color=0x3498db,
        timestamp=now
    )

    lines = []
    for boss in BOSSES.keys():
        if boss in spawn_times:
            t = spawn_times[boss]
            if t > now:
                remaining = t - now
                lines.append(f"**{boss}**\n{t.strftime('%Y-%m-%d %I:%M %p')} — in {format_timedelta(remaining)}")

    if not lines:
        embed.add_field(name="No Spawns", value="⚠️ No upcoming bosses.", inline=False)
    else:
        for i in range(0, len(lines), 10):
            chunk = lines[i:i + 10]
            embed.add_field(name=f"Bosses {i + 1}-{i + len(chunk)}", value="\n\n".join(chunk), inline=False)

    embed.set_footer(text=f"⏱ Updates every 15s • Last updated: {datetime.now(UTC8).strftime('%b %d, %I:%M %p')}")
    return embed


def create_nextspawn_embed():
    now = datetime.now(UTC8)
    embed = discord.Embed(
        title="🕒 Current & Next Boss Spawns (Next 24h)",
        color=0x3498db,
        timestamp=now
    )
    upcoming = []
    for boss in BOSSES.keys():
        if boss in spawn_times:
            next_time = spawn_times[boss]
            time_diff = next_time - now
            if time_diff.total_seconds() <= 0:
                upcoming.append((boss, "🟢 Spawned", now))
            elif timedelta(0) < time_diff <= timedelta(hours=24):
                label = next_time.strftime("%I:%M %p") if next_time.date() == now.date() else f"Tomorrow, {next_time.strftime('%I:%M %p')}"
                upcoming.append((boss, label, next_time))

    upcoming.sort(key=lambda x: x[2])
    if not upcoming:
        embed.add_field(name="No Spawns", value="⚠️ No bosses active or spawning soon.", inline=False)
    else:
        lines = [f"**{boss}**\n{label}" for boss, label, _ in upcoming]
        embed.add_field(name="Spawns", value="\n\n".join(lines), inline=False)
    embed.set_footer(text=f"⏱ Updates every 15s • Last updated: {datetime.now(UTC8).strftime('%b %d, %I:%M %p')}")
    return embed


# --- UTIL: delete after delay ---
async def _delete_after_delay(message):
    await asyncio.sleep(60)
    try:
        await message.delete()
    except Exception:
        pass


def schedule_delete(message):
    try:
        asyncio.create_task(_delete_after_delay(message))
    except Exception:
        pass


# --- COMMANDS (setup / config) ---
@bot.command()
async def setup(ctx, channel: discord.TextChannel):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})
    CONFIG[guild_id]["channel_id"] = channel.id
    save_config()
    await ctx.send(f"✅ Spawn messages will be sent to {channel.mention} for **{ctx.guild.name}**")
    await ctx.message.add_reaction("✅")
    schedule_delete(ctx.message)


@bot.command()
async def setwarningchannel(ctx, channel: discord.TextChannel):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})
    CONFIG[guild_id]["warning_channel_id"] = channel.id
    save_config()
    await ctx.send(f"✅ Warning channel set to {channel.mention} for **{ctx.guild.name}**")
    await ctx.message.add_reaction("✅")
    schedule_delete(ctx.message)


@bot.command()
async def setmention(ctx, role: discord.Role):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})
    CONFIG[guild_id]["mention_role_id"] = role.id
    save_config()
    await ctx.send(f"✅ Mention role set to {role.mention} for **{ctx.guild.name}**")
    await ctx.message.add_reaction("✅")
    schedule_delete(ctx.message)


# --- BOSS SETUP COMMANDS ---
@bot.command()
async def setinterval(ctx, boss: str, hours: int):
    boss = boss.upper()
    BOSSES[boss] = {"type": "respawn", "hours": hours, "last_killed": None, "warned_for": None}
    spawn_times[boss] = datetime.now(UTC8) + timedelta(hours=hours)
    save_bosses()
    await ctx.send(f"✅ Added {boss} with respawn every {hours}h")
    await ctx.message.add_reaction("✅")
    schedule_delete(ctx.message)


@bot.command()
async def setspawn(ctx, boss: str, day: str, hm: str):
    boss = boss.upper()
    day = day.capitalize()
    if boss not in BOSSES:
        BOSSES[boss] = {"type": "weekly", "schedule": []}
    if {"day": day, "time": hm} in BOSSES[boss]["schedule"]:
        await ctx.send(f"⚠️ {boss} already has {day} at {hm} scheduled.")
        schedule_delete(ctx.message)
        return
    BOSSES[boss]["schedule"].append({"day": day, "time": hm})
    save_bosses()
    rebuild_spawn_times()
    await ctx.send(f"✅ Added {boss} spawning every {day} at {hm}")
    await ctx.message.add_reaction("✅")
    schedule_delete(ctx.message)


@bot.command()
async def importbosses(ctx):
    try:
        fn = "boss time.txt"
        if not os.path.exists(fn):
            await ctx.send(f"⚠️ File `{fn}` not found in bot folder.")
            schedule_delete(ctx.message)
            return

        with open(fn, "r", encoding="utf-8") as f:
            lines = f.readlines()

        imported = []
        for line in lines:
            parts = line.strip().split()
            if not parts:
                continue
            if parts[0].lower() == "!setinterval" and len(parts) == 3:
                boss = parts[1].upper()
                try:
                    hours = int(parts[2])
                except ValueError:
                    continue
                BOSSES[boss] = {"type": "respawn", "hours": hours, "last_killed": None, "warned_for": None}
                spawn_times[boss] = datetime.now(UTC8) + timedelta(hours=hours)
                imported.append(boss)
            elif parts[0].lower() == "!setspawn" and len(parts) == 4:
                boss = parts[1].upper()
                day = parts[2].capitalize()
                hm = parts[3]
                if boss not in BOSSES:
                    BOSSES[boss] = {"type": "weekly", "schedule": []}
                if {"day": day, "time": hm} not in BOSSES[boss]["schedule"]:
                    BOSSES[boss]["schedule"].append({"day": day, "time": hm})
                    imported.append(boss)

        save_bosses()
        rebuild_spawn_times()

        boss_list = "\n".join([f"• {b}" for b in imported]) if imported else "⚠️ None found"
        embed = discord.Embed(title="📥 Import Complete", description=f"✅ Imported **{len(imported)} bosses** from `{fn}` successfully.\n\n**Bosses:**\n{boss_list}", color=0x00FF7F)
        await ctx.send(embed=embed)
        await ctx.message.add_reaction("✅")
    except Exception as e:
        await ctx.send(f"⚠️ Import failed: {e}")
        schedule_delete(ctx.message)


@bot.command()
async def killed(ctx, boss: str, hm: str = None, date: str = None):
    boss = boss.upper()
    if boss not in BOSSES:
        await ctx.message.add_reaction("❌")
        return

    try:
        if hm and date:
            kill_time = datetime.strptime(f"{date} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=UTC8)
        elif hm:
            today_str = datetime.now(UTC8).strftime("%Y-%m-%d")
            kill_time = datetime.strptime(f"{today_str} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=UTC8)
        else:
            kill_time = datetime.now(UTC8)
    except ValueError:
        await ctx.send("⚠️ Invalid format. Use `!killed <boss> HH:MM` or `!killed <boss> HH:MM YYYY-MM-DD`")
        return

    if BOSSES[boss]["type"] == "respawn":
        next_time = kill_time + timedelta(hours=BOSSES[boss]["hours"])
        spawn_times[boss] = next_time
        BOSSES[boss]["last_killed"] = kill_time.strftime("%Y-%m-%d %H:%M:%S")
        BOSSES[boss]["warned_for"] = None
        save_bosses()
        await ctx.send(
            f"✅ Recorded {boss} kill at {kill_time.strftime('%Y-%m-%d %I:%M %p')}.\n"
            f"Next spawn at {next_time.strftime('%Y-%m-%d %I:%M %p')}."
        )
        await ctx.message.add_reaction("✅")
    elif BOSSES[boss]["type"] == "weekly":
        BOSSES[boss]["last_killed"] = kill_time.strftime("%Y-%m-%d %H:%M:%S")
        next_candidate = None
        for sched in BOSSES[boss].get("schedule", []):
            day = sched["day"].capitalize()
            t = datetime.strptime(sched["time"], "%H:%M").time()
            days_map = {"Monday": 0, "Tuesday": 1, "Wednesday": 2,
                        "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6}
            target_day = days_map.get(day)
            if target_day is None:
                continue
            days_ahead = (target_day - kill_time.weekday()) % 7
            candidate = kill_time.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0) + timedelta(days=days_ahead)
            if candidate <= kill_time:
                candidate += timedelta(days=7)
            if not next_candidate or candidate < next_candidate:
                next_candidate = candidate
        if next_candidate:
            spawn_times[boss] = next_candidate
        save_bosses()
        rebuild_spawn_times()
        await ctx.send(
            f"✅ Recorded {boss} weekly kill at {kill_time.strftime('%Y-%m-%d %I:%M %p')}.\n"
            f"Next spawn at {spawn_times.get(boss).strftime('%Y-%m-%d %I:%M %p') if spawn_times.get(boss) else 'N/A'}."
        )
        await ctx.message.add_reaction("✅")


# --- SPAWN / NEXTSPAWN (manual commands) ---
@bot.command()
async def spawn(ctx):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})

    bot.protect_embeds = False
    await asyncio.sleep(0.4)

    old_msg_id = CONFIG[guild_id].get("spawn_message_id")
    if old_msg_id:
        try:
            channel_id = CONFIG[guild_id].get("channel_id")
            if channel_id:
                channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
                old_msg = await channel.fetch_message(old_msg_id)
                bot_deleting.add(old_msg.id)
                await old_msg.delete()
                bot_deleting.remove(old_msg.id)
        except Exception:
            pass

    embed = create_embed()
    msg = await ctx.send(embed=embed)
    CONFIG[guild_id]["spawn_message_id"] = msg.id
    CONFIG[guild_id]["channel_id"] = ctx.channel.id
    save_config()
    await ctx.message.add_reaction("✅")

    await asyncio.sleep(1)
    bot.protect_embeds = True


@bot.command()
async def nextspawn(ctx):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})

    bot.protect_embeds = False
    await asyncio.sleep(0.4)

    old_msg_id = CONFIG[guild_id].get("nextspawn_message_id")
    if old_msg_id:
        try:
            channel_id = CONFIG[guild_id].get("channel_id")
            if channel_id:
                channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
                old_msg = await channel.fetch_message(old_msg_id)
                bot_deleting.add(old_msg.id)
                await old_msg.delete()
                bot_deleting.remove(old_msg.id)
        except Exception:
            pass

    embed = create_nextspawn_embed()
    msg = await ctx.send(embed=embed)
    CONFIG[guild_id]["nextspawn_message_id"] = msg.id
    CONFIG[guild_id]["channel_id"] = ctx.channel.id
    save_config()
    await ctx.message.add_reaction("✅")

    await asyncio.sleep(1)
    bot.protect_embeds = True


# --- ALERT / TEST ---
@bot.command()
async def testwarn(ctx, boss: str):
    boss = boss.upper()
    if boss not in BOSSES or boss not in spawn_times:
        await ctx.send(f"⚠️ Boss `{boss}` not found.")
        return

    guild_id = str(ctx.guild.id)
    cfg = CONFIG.get(guild_id, {})
    warning_channel_id = cfg.get("warning_channel_id")
    if not warning_channel_id:
        await ctx.send("⚠️ No warning channel set. Use `!setwarningchannel #channel` first.")
        return

    channel = bot.get_channel(warning_channel_id) or await bot.fetch_channel(warning_channel_id)
    mention_role_id = cfg.get("mention_role_id")
    mention_text = f"<@&{mention_role_id}>" if mention_role_id else ""

    spawn_time = spawn_times[boss]
    msg = (
        f"⚠️ **{boss}** will spawn in ~5 minutes! "
        f"({spawn_time.strftime('%Y-%m-%d %I:%M %p')}) {mention_text}"
    )
    await channel.send(msg)
    await ctx.message.add_reaction("✅")


# --- MANAGEMENT COMMANDS ---
@bot.command()
async def listbosses(ctx):
    now = datetime.now(UTC8)
    if not BOSSES:
        await ctx.send("⚠️ No bosses are currently set.")
        return

    lines = []
    for boss, data in BOSSES.items():
        next_time = spawn_times.get(boss)
        if next_time:
            time_left = format_timedelta(next_time - now)
            spawn_info = f"Next spawn: {next_time.strftime('%Y-%m-%d %I:%M %p')} (in {time_left})"
        else:
            spawn_info = "Next spawn: ❌ Not scheduled"

        if data["type"] == "respawn":
            lines.append(f"**{boss}**\nRespawn every {data['hours']}h — {spawn_info}")
        elif data["type"] == "weekly":
            schedules = ", ".join([f"{s['day']} {s['time']}" for s in data.get('schedule', [])])
            lines.append(f"**{boss}**\nWeekly: {schedules} — {spawn_info}")

    msg = "\n\n".join(lines)
    # send as chunked message if very long
    if len(msg) < 1900:
        await ctx.send(f"📜 **Boss List:**\n{msg}")
    else:
        # split into smaller messages
        parts = [msg[i:i+1900] for i in range(0, len(msg), 1900)]
        for p in parts:
            await ctx.send(p)


@bot.command()
async def deleteboss(ctx, boss: str):
    boss = boss.upper()
    if boss not in BOSSES:
        await ctx.send(f"⚠️ Boss `{boss}` not found.")
        return

    del BOSSES[boss]
    spawn_times.pop(boss, None)
    save_bosses()
    await ctx.send(f"🗑️ Deleted boss `{boss}` successfully.")
    await ctx.message.add_reaction("✅")


@bot.command()
async def clearallbosses(ctx):
    await ctx.send("⚠️ Are you sure you want to delete **ALL bosses**? Type `confirm` to proceed.")

    def check(msg):
        return msg.author == ctx.author and msg.content.lower() == "confirm"

    try:
        msg = await bot.wait_for("message", check=check, timeout=15)
        BOSSES.clear()
        spawn_times.clear()
        save_bosses()
        await ctx.send("🗑️ All bosses cleared successfully.")
        await ctx.message.add_reaction("✅")
    except asyncio.TimeoutError:
        await ctx.send("❌ Cancelled — no confirmation received.")
        await ctx.message.add_reaction("❌")


@bot.command()
async def status(ctx):
    now = datetime.now(UTC8)

    total_bosses = len(BOSSES)
    weekly = sum(1 for b in BOSSES.values() if b.get("type") == "weekly")
    respawn = sum(1 for b in BOSSES.values() if b.get("type") == "respawn")

    # Find next spawn
    if spawn_times:
        next_boss, next_time = min(spawn_times.items(), key=lambda x: x[1])
        time_until = next_time - now
        next_info = f"**{next_boss}** — {next_time.strftime('%Y-%m-%d %I:%M %p')} (in {format_timedelta(time_until)})"
    else:
        next_info = "⚠️ None scheduled."

    # Check if tasks are running
    updates_running = "🟢 Running" if update_spawn_message.is_running() else "🔴 Stopped"
    alerts_running = "🟢 Running" if warning_alert_task.is_running() else "🔴 Stopped"
    backups_running = "🟢 Running" if auto_backup_task.is_running() else "🔴 Stopped"

    # Find most recent backup file (optional)
    backup_dir = Path("backups")
    if backup_dir.exists():
        backups = list(backup_dir.glob("config_backup_*.json"))
        if backups:
            last_backup = max(backups, key=os.path.getctime).stem.replace("config_backup_", "")
        else:
            last_backup = "No backups yet"
    else:
        last_backup = "No backups yet"

    embed = discord.Embed(
        title="🤖 Bot Status",
        color=0x00FF7F,
        timestamp=now
    )
    embed.add_field(name="Bosses", value=f"{total_bosses} total ({weekly} weekly, {respawn} respawn)", inline=False)
    embed.add_field(name="Auto Updates", value=updates_running, inline=True)
    embed.add_field(name="5-Min Alerts", value=alerts_running, inline=True)
    embed.add_field(name="Auto Backup", value=backups_running, inline=True)
    embed.add_field(name="Soonest Spawn", value=next_info, inline=False)
    embed.add_field(name="Last Backup", value=last_backup, inline=False)
    embed.set_footer(text="Use !listbosses to view all bosses")

    await ctx.send(embed=embed)


# --- AUTO UPDATE / ALERT / BACKUP LOOPS ---
@tasks.loop(seconds=15)
async def update_spawn_message():
    for guild_id, cfg in list(CONFIG.items()):
        try:
            channel_id = cfg.get("channel_id")
            if not channel_id:
                continue
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            if cfg.get("spawn_message_id"):
                try:
                    msg = await channel.fetch_message(cfg["spawn_message_id"])
                    await msg.edit(embed=create_embed())
                except discord.NotFound:
                    pass
            if cfg.get("nextspawn_message_id"):
                try:
                    msg = await channel.fetch_message(cfg["nextspawn_message_id"])
                    await msg.edit(embed=create_nextspawn_embed())
                except discord.NotFound:
                    pass
        except Exception as e:
            print(f"⚠️ Update failed in guild {guild_id}: {e}")


@tasks.loop(seconds=60)
async def warning_alert_task():
    now = datetime.now(UTC8)

    for guild_id, cfg in list(CONFIG.items()):
        try:
            warning_channel_id = cfg.get("warning_channel_id")
            if not warning_channel_id:
                continue

            channel = bot.get_channel(warning_channel_id) or await bot.fetch_channel(warning_channel_id)
            mention_role_id = cfg.get("mention_role_id")
            mention_text = f"<@&{mention_role_id}>" if mention_role_id else ""

            for boss, spawn_time in spawn_times.items():
                if spawn_time <= now:
                    continue
                time_until_spawn = spawn_time - now

                # 5-minute warning
                if 0 < time_until_spawn.total_seconds() <= 300:
                    boss_data = BOSSES.get(boss, {})
                    if boss_data.get("warned_for") != spawn_time.strftime("%Y-%m-%d %H:%M:%S"):
                        msg = (
                            f"⚠️ **{boss}** will spawn in ~5 minutes! "
                            f"({spawn_time.strftime('%Y-%m-%d %I:%M %p')}) {mention_text}"
                        )
                        await channel.send(msg)
                        BOSSES[boss]["warned_for"] = spawn_time.strftime("%Y-%m-%d %H:%M:%S")
                        save_bosses()
        except Exception as e:
            print(f"⚠️ Warning alert failed in guild {guild_id}: {e}")


@tasks.loop(hours=3)
async def auto_backup_task():
    auto_backup()


# --- PROTECT EMBEDS: recreate if someone manually deletes a bot embed ---
@bot.event
async def on_message_delete(message):
    if not getattr(bot, "protect_embeds", True):
        return
    if message.id in bot_deleting:
        return
    if message.author != bot.user:
        return
    guild = message.guild
    if not guild:
        return
    guild_id = str(guild.id)
    if guild_id not in CONFIG:
        return
    cfg = CONFIG[guild_id]
    channel_id = cfg.get("channel_id")
    if not channel_id:
        return
    try:
        channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    except Exception:
        return

    try:
        if cfg.get("spawn_message_id") == message.id:
            new_msg = await channel.send(embed=create_embed())
            CONFIG[guild_id]["spawn_message_id"] = new_msg.id
            save_config()
            print(f"♻️ Reposted spawn embed in {guild.name}")
        elif cfg.get("nextspawn_message_id") == message.id:
            new_msg = await channel.send(embed=create_nextspawn_embed())
            CONFIG[guild_id]["nextspawn_message_id"] = new_msg.id
            save_config()
            print(f"♻️ Reposted nextspawn embed in {guild.name}")
    except Exception as e:
        print(f"⚠️ Failed to repost embed in {guild.name}: {e}")


# --- BOT READY ---
@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user}")
    load_config()
    load_bosses()
    rebuild_spawn_times()
    if not update_spawn_message.is_running():
        update_spawn_message.start()
    if not auto_backup_task.is_running():
        auto_backup_task.start()
    if not warning_alert_task.is_running():
        warning_alert_task.start()

    # Fixed presence text (set once)
    activity = discord.Activity(
        type=discord.ActivityType.watching,
        name=f"{len(BOSSES)} bosses | !status"
    )
    await bot.change_presence(status=discord.Status.online, activity=activity)

    print("🚀 All systems running. Updating every 15 seconds.")


# --- RUN ---
if not TOKEN:
    raise RuntimeError("❌ DISCORD_TOKEN environment variable not set in .env")

bot.run(TOKEN)
