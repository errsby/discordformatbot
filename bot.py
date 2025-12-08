import os
import re
import json
import asyncio
import logging
from typing import List, Tuple, Dict, Optional, Any

import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), ".env"), override=True)

TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("Set DISCORD_BOT_TOKEN in your environment.")

CHANNEL_REGEX_MAP_RAW = os.getenv("CHANNEL_REGEX_MAP", "").strip()

CHANNEL_HINTS_RAW = os.getenv("CHANNEL_FORMAT_HINTS", "").strip()

MIN_MP3_BYTES = int(os.getenv("MIN_MP3_BYTES", "0"))
ALLOW_MULTIPLE_MP3 = os.getenv("ALLOW_MULTIPLE_MP3", "0").strip() == "1"

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)

def _compile_regex(pattern: str) -> re.Pattern:
    return re.compile(pattern, flags=re.MULTILINE | re.IGNORECASE)

def repair_regex_from_env(pat: str) -> str:
    if "\x08" in pat:
        pat = pat.replace("\x08", r"\b")
    return pat

def visible_regex_for_embed(pat: str) -> str:
    return pat.encode("unicode_escape").decode("ascii")

def sanitize_for_code_block(s: str) -> str:
    return s.replace("```", "\\`\\`\\`").replace("`", "\\`")

def load_channel_regex_map(raw: str) -> Tuple[
    Dict[int, re.Pattern],
    Dict[int, str],
    Dict[int, bool],
    Dict[int, bool],
]:
    compiled: Dict[int, re.Pattern] = {}
    raw_strs: Dict[int, str] = {}
    require_reply: Dict[int, bool] = {}
    require_attachment: Dict[int, bool] = {}

    if not raw:
        return compiled, raw_strs, require_reply, require_attachment

    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            for k, v in obj.items():
                try:
                    cid = int(k)
                except Exception:
                    log.error("CHANNEL_REGEX_MAP key is not an integer: %r", k)
                    continue

                if isinstance(v, str):
                    pat = repair_regex_from_env(v)
                    try:
                        compiled[cid] = _compile_regex(pat)
                        raw_strs[cid] = pat
                        require_reply[cid] = False
                        require_attachment[cid] = True
                    except Exception as e:
                        log.error("Regex compile error for channel %s: %s", k, e)

                elif isinstance(v, dict):
                    pat = repair_regex_from_env(str(v.get("regex", "")))
                    if not pat:
                        log.error("CHANNEL_REGEX_MAP[%s] missing 'regex' field.", k)
                        continue
                    try:
                        compiled[cid] = _compile_regex(pat)
                        raw_strs[cid] = pat
                        require_reply[cid] = bool(v.get("require_reply", False))
                        require_attachment[cid] = bool(v.get("require_attachment", True))
                    except Exception as e:
                        log.error("Regex compile error for channel %s: %s", k, e)
                else:
                    log.error("Unsupported value type for CHANNEL_REGEX_MAP[%s]: %r", k, type(v))
            return compiled, raw_strs, require_reply, require_attachment
    except json.JSONDecodeError:
        pass

    try:
        pairs = [p for p in raw.split(";") if p.strip()]
        for pair in pairs:
            if "=" not in pair:
                continue
            cid_str, pat = pair.split("=", 1)
            try:
                cid = int(cid_str.strip())
                pat = repair_regex_from_env(pat)
                compiled[cid] = _compile_regex(pat)
                raw_strs[cid] = pat
                require_reply[cid] = False
                require_attachment[cid] = True
            except Exception as e:
                log.error("Failed parsing/compiling fallback CHANNEL_REGEX_MAP entry '%s': %s", pair, e)
    except Exception as e:
        log.error("Failed parsing CHANNEL_REGEX_MAP fallback format: %s", e)

    return compiled, raw_strs, require_reply, require_attachment

def load_channel_hints(raw: str) -> Dict[int, str]:
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            parsed: Dict[int, str] = {}
            for k, v in obj.items():
                try:
                    parsed[int(k)] = str(v)
                except Exception:
                    log.error("CHANNEL_FORMAT_HINTS key not int or value not str: %r -> %r", k, v)
            return parsed
    except Exception as e:
        log.error("Failed to parse CHANNEL_FORMAT_HINTS: %s", e)
    return {}

CHANNEL_REGEX_MAP, CHANNEL_REGEX_RAW, CHANNEL_REQUIRE_REPLY, CHANNEL_REQUIRE_ATTACHMENT = load_channel_regex_map(CHANNEL_REGEX_MAP_RAW)
CHANNEL_FORMAT_HINTS: Dict[int, str] = load_channel_hints(CHANNEL_HINTS_RAW)

def pattern_for_channel(channel_id: int) -> Optional[re.Pattern]:
    return CHANNEL_REGEX_MAP.get(channel_id)

def pattern_text_for_channel(channel_id: int) -> Optional[str]:
    return CHANNEL_REGEX_RAW.get(channel_id)

def hint_for_channel(channel_id: int) -> Optional[str]:
    return CHANNEL_FORMAT_HINTS.get(channel_id)

def require_reply_for_channel(channel_id: int) -> bool:
    return CHANNEL_REQUIRE_REPLY.get(channel_id, False)

def require_attachment_for_channel(channel_id: int) -> bool:
    return CHANNEL_REQUIRE_ATTACHMENT.get(channel_id, True)

def find_bots_channel(guild: discord.Guild) -> Optional[discord.TextChannel]:
    for ch in guild.text_channels:
        if ch.name.lower() == "bots":
            perms = ch.permissions_for(guild.me)
            if perms.send_messages:
                return ch
    return None

def mp3_urls_from_message(message: discord.Message) -> List[str]:
    urls = []
    for att in message.attachments:
        filename = (att.filename or "").lower()
        content_type = (att.content_type or "").lower()
        size_ok = (MIN_MP3_BYTES == 0) or (att.size is None) or (att.size >= MIN_MP3_BYTES)
        is_mp3 = filename.endswith(".mp3") or content_type == "audio/mpeg"
        if is_mp3 and size_ok:
            urls.append(att.url)
    return urls

def validate_basic(message: discord.Message, used_re: re.Pattern, require_attachment: bool) -> Tuple[bool, List[str], List[str]]:
    reasons: List[str] = []
    content = message.content or ""

    if not used_re.search(content):
        reasons.append("Your message does not match the required template for this channel.")

    mp3_urls: List[str] = []
    if require_attachment:
        mp3_urls = mp3_urls_from_message(message)
        if not mp3_urls:
            reasons.append("No MP3 attachment was found.")
        elif not ALLOW_MULTIPLE_MP3 and len(mp3_urls) > 1:
            reasons.append("Multiple MP3 attachments found; only one is allowed.")
    else:
        mp3_urls = mp3_urls_from_message(message)

    return (len(reasons) == 0, reasons, mp3_urls)

async def validate_reply_requirement(message: discord.Message, must_reply_to_latest: bool) -> Optional[str]:
    if not must_reply_to_latest:
        return None

    prev_message: Optional[discord.Message] = None
    async for m in message.channel.history(limit=2):
        if m.id != message.id:
            prev_message = m
            break

    if prev_message is None:
        return "There is no previous message to reply to in this channel."

    if not message.reference or not message.reference.message_id:
        return "You must reply to the most recent message in this channel."

    if message.reference.message_id != prev_message.id:
        return "You must reply to the most recent message in this channel."

    return None

def make_error_embed(
    message: discord.Message,
    reasons: List[str],
    mp3_urls: List[str],
) -> discord.Embed:
    channel_name = f"#{getattr(message.channel, 'name', 'unknown')}"
    embed = discord.Embed(
        title="Your message was removed",
        description=f"From {channel_name} in **{message.guild.name}**\n\nPlease fix the issues below and try again.",
        color=discord.Color.red(),
    )

    if reasons:
        embed.add_field(
            name="What went wrong",
            value="\n".join(f"• {r}" for r in reasons),
            inline=False,
        )

    hint = hint_for_channel(message.channel.id)
    if hint:
        embed.add_field(
            name="Expected format",
            value=hint,
            inline=False,
        )
    else:
        pat_text = pattern_text_for_channel(message.channel.id) or "<missing pattern>"
        rendered = visible_regex_for_embed(pat_text)
        safe_regex = sanitize_for_code_block(rendered)
        embed.add_field(
            name="Expected regex",
            value=f"```\n{safe_regex}\n```",
            inline=False,
        )

    if message.content:
        show = message.content
        if len(show) > 1024:
            show = show[:1000] + "… (truncated)"
        embed.add_field(
            name="Your original content",
            value=f"```\n{sanitize_for_code_block(show)}\n```",
            inline=False,
        )

    if mp3_urls:
        embed.add_field(
            name="Your MP3(s)",
            value="\n".join(mp3_urls),
            inline=False,
        )

    return embed

async def safe_dm(user: discord.User | discord.Member, embed: discord.Embed) -> bool:
    try:
        await user.send(embed=embed)
        return True
    except (discord.Forbidden, discord.HTTPException):
        return False

def find_bots_channel(guild: discord.Guild) -> Optional[discord.TextChannel]:
    for ch in guild.text_channels:
        if ch.name.lower() == "bots":
            perms = ch.permissions_for(guild.me)
            if perms.send_messages:
                return ch
    return None

@bot.event
async def on_ready():
    log.info("Logged in as %s (%d)", bot.user, bot.user.id)
    if not CHANNEL_REGEX_MAP:
        log.warning("CHANNEL_REGEX_MAP is empty. The bot will not enforce any channels.")

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None:
        return

    used_re = pattern_for_channel(message.channel.id)
    if not used_re:
        return

    perms: discord.Permissions = message.channel.permissions_for(message.guild.me)
    if not perms.manage_messages:
        return

    need_reply = require_reply_for_channel(message.channel.id)
    need_attachment = require_attachment_for_channel(message.channel.id)

    is_valid, reasons, mp3_urls = validate_basic(message, used_re, need_attachment)

    reply_err = await validate_reply_requirement(message, need_reply)
    if reply_err:
        reasons.append(reply_err)

    if not reasons:
        return

    embed = make_error_embed(message, reasons, mp3_urls)

    try:
        await message.delete()
    except discord.Forbidden:
        log.warning("Insufficient hierarchy to delete message %s; skipping actions.", message.id)
        return
    except discord.HTTPException:
        log.exception("Failed to delete message %s; skipping actions.", message.id)
        return

    dm_ok = await safe_dm(message.author, embed)
    if not dm_ok:
        bots_ch = find_bots_channel(message.guild)
        if bots_ch:
            try:
                notice = await bots_ch.send(content=f"{message.author.mention}", embed=embed)
                async def _del_after(msg: discord.Message):
                    try:
                        await asyncio.sleep(600)
                        await msg.delete()
                    except discord.HTTPException:
                        pass
                bot.loop.create_task(_del_after(notice))
            except discord.HTTPException:
                log.exception("Failed to post fallback embed in #bots for user %s", message.author.id)
        else:
            log.info("No #bots channel (or no permission) for guild %s", message.guild.id)

bot.run(TOKEN)