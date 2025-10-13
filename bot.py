import discord
from discord.ext import commands, tasks
import json
import os
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
import shutil
from pathlib import Path
import asyncio

# --- CONFIG ---
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
CONFIG_FILE = "config.json"
BOSSES_FILE = "bosses.json"
UTC8 = timezone(timedelta(hours=8))

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

CONFIG = {}
BOSSES = {}
spawn_times = {}
last_spawn_message = None
last_nextspawn_message = None


# --- CONFIG LOAD/SAVE ---
def save_config():
    with open(CONFIG_FILE, "w") as f:
        json.dump(CONFIG, f, indent=4)
    with open("config_backup.json", "w") as f:
        json.dump(CONFIG, f, indent=4)


def load_config():
    global CONFIG
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r") as f:
                CONFIG = json.load(f)
        elif os.path.exists("config_backup.json"):
            with open("config_backup.json", "r") as f:
                CONFIG = json.load(f)
            save_config()
        else:
            CONFIG = {}
            save_config()
    except Exception as e:
        print(f"⚠️ Failed to load config: {e}")
        CONFIG = {}
        save_config()


# --- BOSSES LOAD/SAVE ---
def save_bosses():
    with open(BOSSES_FILE, "w") as f:
        json.dump(BOSSES, f, indent=4)
    with open("bosses_backup.json", "w") as f:
        json.dump(BOSSES, f, indent=4)


def load_bosses():
    global BOSSES
    try:
        if os.path.exists(BOSSES_FILE):
            with open(BOSSES_FILE, "r") as f:
                BOSSES = json.load(f)
        elif os.path.exists("bosses_backup.json"):
            with open("bosses_backup.json", "r") as f:
                BOSSES = json.load(f)
            save_bosses()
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
        bosses_backup = f"backups/bosses_backup_{timestamp}.json"
        config_backup = f"backups/config_backup_{timestamp}.json"

        shutil.copy("bosses.json", bosses_backup)
        shutil.copy("config.json", config_backup)
        print(f"💾 Auto-backup created at {timestamp}")

        # Keep only 10 most recent backups
        for prefix in ["bosses_backup_", "config_backup_"]:
            backups = sorted(Path("backups").glob(f"{prefix}*.json"), key=os.path.getmtime, reverse=True)
            for old_file in backups[10:]:
                try:
                    os.remove(old_file)
                except Exception as e:
                    print(f"⚠️ Failed to delete old backup {old_file}: {e}")

    except Exception as e:
        print(f"⚠️ Auto-backup failed: {e}")


# --- SPAWN CALCULATIONS ---
def rebuild_spawn_times():
    now = datetime.now(UTC8)
    spawn_times.clear()
    for boss, data in BOSSES.items():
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
            for sched in data["schedule"]:
                day = sched["day"].capitalize()
                t = datetime.strptime(sched["time"], "%H:%M").time()
                days_map = {
                    "Monday": 0, "Tuesday": 1, "Wednesday": 2,
                    "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6
                }
                target_day = days_map[day]
                days_ahead = (target_day - now.weekday()) % 7
                candidate = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0) + timedelta(days=days_ahead)
                if candidate <= now:
                    candidate += timedelta(days=7)
                if boss not in spawn_times or candidate < spawn_times[boss]:
                    spawn_times[boss] = candidate


# --- HELPER ---
def format_timedelta(td):
    seconds = int(td.total_seconds())
    d, seconds = divmod(seconds, 86400)
    h, seconds = divmod(seconds, 3600)
    m, s = divmod(seconds, 60)
    parts = []
    if d > 0:
        parts.append(f"{d}d")
    if h > 0:
        parts.append(f"{h}h")
    if m > 0:
        parts.append(f"{m}m")
    if s > 0 or not parts:
        parts.append(f"{s}s")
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
                lines.append(f"**{boss.upper()}**\n{t.strftime('%Y-%m-%d %I:%M %p')} — in {format_timedelta(remaining)}")

    if not lines:
        embed.add_field(name="No Spawns", value="⚠️ No upcoming bosses.", inline=False)
    else:
        for i in range(0, len(lines), 10):
            chunk = lines[i:i + 10]
            embed.add_field(
                name=f"Bosses {i + 1}-{i + len(chunk)}",
                value="\n\n".join(chunk),
                inline=False
            )

    embed.set_footer(text="⏱ Updates every 15s")
    return embed


def create_nextspawn_embed():
    now = datetime.now(UTC8)
    embed = discord.Embed(
        title="🕒 Current & Next Boss Spawns (Next 24h)",
        color=0x3498db,
        timestamp=now
    )
    upcoming = []
    for boss in BOSSES:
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
        lines = [f"**{boss.upper()}**\n{label}" for boss, label, _ in upcoming]
        embed.add_field(name="Spawns", value="\n\n".join(lines), inline=False)
    embed.set_footer(text="⏱ Updates every 15s")
    return embed


# --- COMMANDS ---
@bot.command()
async def setup(ctx, channel: discord.TextChannel):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})
    CONFIG[guild_id]["channel_id"] = channel.id
    save_config()
    await ctx.send(f"✅ Spawn messages will be sent to {channel.mention} for **{ctx.guild.name}**")
    await ctx.message.add_reaction("✅")


@bot.command()
async def setwarningchannel(ctx, channel: discord.TextChannel):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})
    CONFIG[guild_id]["warning_channel_id"] = channel.id
    save_config()
    await ctx.send(f"✅ Warning channel set to {channel.mention} for **{ctx.guild.name}**")
    await ctx.message.add_reaction("✅")


@bot.command()
async def setmention(ctx, role: discord.Role):
    guild_id = str(ctx.guild.id)
    CONFIG[guild_id] = CONFIG.get(guild_id, {})
    CONFIG[guild_id]["mention_role_id"] = role.id
    save_config()
    await ctx.send(f"✅ Mention role set to {role.mention} for **{ctx.guild.name}**")
    await ctx.message.add_reaction("✅")


@bot.command()
async def setinterval(ctx, boss: str, hours: int):
    boss = boss.upper()
    BOSSES[boss] = {"type": "respawn", "hours": hours, "last_killed": None, "warned_for": None}
    spawn_times[boss] = datetime.now(UTC8) + timedelta(hours=hours)
    save_bosses()
    await ctx.send(f"✅ Added {boss} with respawn every {hours}h")
    await ctx.message.add_reaction("✅")


@bot.command()
async def setspawn(ctx, boss: str, day: str, hm: str):
    boss = boss.upper()
    day = day.capitalize()
    if boss not in BOSSES:
        BOSSES[boss] = {"type": "weekly", "schedule": []}
    if {"day": day, "time": hm} in BOSSES[boss]["schedule"]:
        await ctx.send(f"⚠️ {boss} already has {day} at {hm} scheduled.")
        return
    BOSSES[boss]["schedule"].append({"day": day, "time": hm})
    save_bosses()
    rebuild_spawn_times()
    await ctx.send(f"✅ Added {boss} spawning every {day} at {hm}")
    await ctx.message.add_reaction("✅")


@bot.command()
async def importbosses(ctx):
    try:
        with open("boss time.txt", "r") as f:
            lines = f.readlines()
        imported = 0
        for line in lines:
            parts = line.strip().split()
            if not parts:
                continue
            if parts[0].lower() == "!setinterval" and len(parts) == 3:
                boss = parts[1].upper()
                hours = int(parts[2])
                BOSSES[boss] = {"type": "respawn", "hours": hours, "last_killed": None, "warned_for": None}
                spawn_times[boss] = datetime.now(UTC8) + timedelta(hours=hours)
                imported += 1
            elif parts[0].lower() == "!setspawn" and len(parts) == 4:
                boss = parts[1].upper()
                day = parts[2].capitalize()
                hm = parts[3]
                if boss not in BOSSES:
                    BOSSES[boss] = {"type": "weekly", "schedule": []}
                if {"day": day, "time": hm} not in BOSSES[boss]["schedule"]:
                    BOSSES[boss]["schedule"].append({"day": day, "time": hm})
                imported += 1
        save_bosses()
        rebuild_spawn_times()
        await ctx.send(f"✅ Imported {imported} bosses from file (converted to 12-hour format).")
        await ctx.message.add_reaction("✅")
    except Exception as e:
        await ctx.send(f"⚠️ Import failed: {e}")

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
        for sched in BOSSES[boss]["schedule"]:
            day = sched["day"].capitalize()
            t = datetime.strptime(sched["time"], "%H:%M").time()
            days_map = {"Monday": 0, "Tuesday": 1, "Wednesday": 2,
                        "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6}
            target_day = days_map[day]
            days_ahead = (target_day - kill_time.weekday()) % 7
            candidate = kill_time.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0) + timedelta(days=days_ahead)
            if candidate <= kill_time:
                candidate += timedelta(days=7)
            if not next_candidate or candidate < next_candidate:
                next_candidate = candidate
        if next_candidate:
            spawn_times[boss] = next_candidate
        save_bosses()
        await ctx.send(
            f"✅ Recorded {boss} kill at {kill_time.strftime('%Y-%m-%d %I:%M %p')}.\n"
            f"Next spawn at {next_candidate.strftime('%Y-%m-%d %I:%M %p')}."
        )
        await ctx.message.add_reaction("✅")


@bot.command()
async def testwarn(ctx, boss: str):
    boss = boss.upper()
    if boss not in BOSSES:
        await ctx.send(f"⚠️ Boss {boss} not found.")
        return
    now = datetime.now(UTC8)
    test_time = now + timedelta(minutes=5)
    spawn_times[boss] = test_time
    BOSSES[boss]["warned_for"] = None
    save_bosses()
    await ctx.send(f"✅ Test warning: {boss} will 'spawn' at {test_time.strftime('%Y-%m-%d %I:%M %p')} (in 5m).")


@bot.command()
async def spawn(ctx):
    global last_spawn_message
    embed = create_embed()
    last_spawn_message = await ctx.send(embed=embed)
    await ctx.message.add_reaction("✅")


@bot.command()
async def nextspawn(ctx):
    global last_nextspawn_message
    embed = create_nextspawn_embed()
    last_nextspawn_message = await ctx.send(embed=embed)
    await ctx.message.add_reaction("✅")


# --- AUTO UPDATE LOOP ---
@tasks.loop(seconds=15)
async def update_spawn_message():
    global last_spawn_message, last_nextspawn_message
    now = datetime.now(UTC8)

    for boss, t in spawn_times.items():
        seconds_left = (t - now).total_seconds()

        # Warn 5 minutes before spawn
        if 240 <= seconds_left <= 300:
            warned_for = BOSSES[boss].get("warned_for")
            if warned_for != t.strftime("%Y-%m-%d %H:%M:%S"):
                for guild_id, cfg in CONFIG.items():
                    channel_id = cfg.get("warning_channel_id")
                    if not channel_id:
                        continue

                    channel = bot.get_channel(channel_id)
                    if channel is None:
                        try:
                            channel = await bot.fetch_channel(channel_id)
                        except Exception as e:
                            print(f"⚠️ Could not fetch warning channel {channel_id}: {e}")
                            continue

                    mention_tag = ""
                    role_id = cfg.get("mention_role_id")
                    if role_id:
                        mention_tag = f"<@&{role_id}>"

                    message_content = (
                        f"⚠️ **{boss.upper()}** will spawn in ~5 minutes! "
                        f"({t.strftime('%Y-%m-%d %I:%M %p')}) {mention_tag}"
                    )

                    for attempt in range(3):
                        try:
                            await channel.send(message_content)
                            print(f"✅ Sent warning for {boss} in guild {guild_id} ({channel.id})")
                            break
                        except discord.Forbidden:
                            print(f"⚠️ Cannot send message in guild {guild_id} ({channel.id})")
                            break
                        except discord.HTTPException as e:
                            print(f"⚠️ HTTP error while sending warning: {e} (attempt {attempt+1}/3)")
                            await asyncio.sleep(5)
                        except Exception as e:
                            print(f"⚠️ Unexpected error while sending warning: {e}")
                            break

                BOSSES[boss]["warned_for"] = t.strftime("%Y-%m-%d %H:%M:%S")
                save_bosses()

    # Update live embeds safely
    if last_spawn_message:
        try:
            await last_spawn_message.edit(embed=create_embed())
        except (discord.NotFound, discord.HTTPException) as e:
            print(f"⚠️ Failed to update spawn message: {e}")
    if last_nextspawn_message:
        try:
            await last_nextspawn_message.edit(embed=create_nextspawn_embed())
        except (discord.NotFound, discord.HTTPException) as e:
            print(f"⚠️ Failed to update nextspawn message: {e}")


@tasks.loop(hours=3)
async def auto_backup_task():
    auto_backup()


# --- ONLINE/OFFLINE STATUS HANDLER ---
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

    for guild_id, cfg in CONFIG.items():
        channel_id = cfg.get("warning_channel_id")
        if not channel_id:
            continue

        try:
            channel = bot.get_channel(channel_id)
            if channel is None:
                channel = await bot.fetch_channel(channel_id)

            status_message_id = cfg.get("status_message_id")
            status_message = None
            if status_message_id:
                try:
                    status_message = await channel.fetch_message(status_message_id)
                except discord.NotFound:
                    status_message = None

            embed = discord.Embed(
                title="🟢 Boss Tracker Online",
                description="The bot is now online and actively monitoring boss spawns.",
                color=0x2ecc71,
                timestamp=datetime.now(UTC8)
            )
            embed.set_footer(text="Last updated")

            if status_message:
                await status_message.edit(embed=embed)
                print(f"♻️ Updated existing status message in guild {guild_id}.")
            else:
                new_msg = await channel.send(embed=embed)
                CONFIG[guild_id]["status_message_id"] = new_msg.id
                save_config()
                print(f"📢 Created new status message in guild {guild_id}.")

        except Exception as e:
            print(f"⚠️ Could not send or edit status message in guild {guild_id}: {e}")

    print("🚀 All systems active. Monitoring boss spawns every 15 seconds.")


@bot.event
async def on_disconnect():
    print("⚠️ Bot is disconnecting... updating status messages.")
    for guild_id, cfg in CONFIG.items():
        channel_id = cfg.get("warning_channel_id")
        status_message_id = cfg.get("status_message_id")
        if not channel_id or not status_message_id:
            continue
        try:
            channel = bot.get_channel(channel_id)
            if channel is None:
                channel = await bot.fetch_channel(channel_id)
            msg = await channel.fetch_message(status_message_id)
            embed = discord.Embed(
                title="🔴 Boss Tracker Offline",
                description="The bot is currently offline or restarting. Spawn tracking is paused.",
                color=0xe74c3c,
                timestamp=datetime.now(UTC8)
            )
            embed.set_footer(text="Last updated")
            await msg.edit(embed=embed)
            print(f"🔌 Updated status message to OFFLINE in guild {guild_id}.")
        except Exception as e:
            print(f"⚠️ Could not update offline status in guild {guild_id}: {e}")


# --- RUN BOT ---
if not TOKEN:
    raise RuntimeError("❌ DISCORD_TOKEN environment variable not set!")

bot.run(TOKEN)
