# Discord Format Bot

A Discord bot that enforces message formatting rules in specific channels. Messages that don't match the required format are automatically deleted, and the author is notified with details about what went wrong.

## Features

- **Per-channel regex enforcement** — configure a regex pattern per channel; non-matching messages are deleted
- **MP3 attachment validation** — optionally require (or allow) MP3 file attachments
- **Reply enforcement** — optionally require that a message is a reply to the most recent message in the channel
- **DM notifications** — deleted message authors receive an embed explaining the issue
- **Fallback to #bots channel** — if the DM fails, the bot posts the error embed in a `#bots` channel and auto-deletes it after 10 minutes
- **Human-readable format hints** — optionally show a plain-text format description instead of the raw regex

## Requirements

- Python 3.10+
- `discord.py`
- `python-dotenv`

Install dependencies:

```bash
pip install discord.py python-dotenv
```

## Configuration

Create a `.env` file in the project root with the following variables:

| Variable | Required | Description |
|---|---|---|
| `DISCORD_BOT_TOKEN` | Yes | Your Discord bot token |
| `CHANNEL_REGEX_MAP` | No | JSON mapping of channel IDs to regex patterns (see below) |
| `CHANNEL_FORMAT_HINTS` | No | JSON mapping of channel IDs to human-readable format descriptions |
| `MIN_MP3_BYTES` | No | Minimum file size in bytes for a valid MP3 (default: `0` = no minimum) |
| `ALLOW_MULTIPLE_MP3` | No | Set to `1` to allow more than one MP3 attachment per message (default: `0`) |

### `CHANNEL_REGEX_MAP` format

**Simple** (attachment required, no reply required):

```json
{
  "123456789012345678": "\\bBeatTitle\\b.*\\bArtist\\b"
}
```

**Extended** (full control):

```json
{
  "123456789012345678": {
    "regex": "\\bBeatTitle\\b.*\\bArtist\\b",
    "require_reply": false,
    "require_attachment": true
  }
}
```

**Legacy semicolon format** (still supported):

```
CHANNEL_REGEX_MAP=123456789012345678=BeatTitle.*Artist;987654321098765432=OtherPattern
```

### `CHANNEL_FORMAT_HINTS` format

```json
{
  "123456789012345678": "Beat Title | Artist Name | BPM | Key"
}
```

When a hint is configured for a channel, it is shown to the user instead of the raw regex pattern.

## Running the Bot

```bash
python bot.py
```

## Required Bot Permissions

- **Read Messages / View Channels**
- **Manage Messages** (to delete non-conforming messages)
- **Send Messages** (to post fallback notifications in `#bots`)
- **Send Messages in Threads** (if applicable)

The bot also requires the `message_content` and `members` privileged intents to be enabled in the [Discord Developer Portal](https://discord.com/developers/applications).

## How It Works

1. A message is posted in a channel that has a regex pattern configured.
2. The bot checks whether the message content matches the regex.
3. If `require_attachment` is `true`, the bot also checks for a valid MP3 attachment.
4. If `require_reply` is `true`, the bot checks that the message is a reply to the most recent message in the channel.
5. If any check fails, the message is deleted and the author receives an embed detailing the issues, including their original message content and any MP3 URLs.
6. If the DM cannot be delivered, the embed is posted in the server's `#bots` channel and automatically deleted after 10 minutes.
