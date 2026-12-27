"""`!arona help` UI: a tiny home page + one button per topic.

Keep it SHORT. Most people only skim: one emoji + one command + a few words per line.
The view is persistent (fixed custom_ids), so old help messages keep working after a restart.
"""
import discord

_COLOR = discord.Color(0x89C4F4)  # Arona's light blue

# key: (button emoji, button label, button row, page title, page body)
PAGES = {
    "home": ("🏠", "Home", 0, "👋 Hi Sensei!", (
        "## 💬 Just @ping me and talk!\n"
        "Replying to my message works too. In DMs, no ping needed.\n\n"
        "**Just chatting? That's all you need.**\nOther stuff: press a button 👇"
    )),
    "fun": ("🎮", "Games & songs", 0, "🎮 Fun stuff", (
        "♟️ **Play chess with me**\n`!arona chess start`\n\n"
        "⚔️ **Play chess with a friend**\n`!arona chess challenge @friend`\n\n"
        "📊 **See your mistakes after a game**\n`!arona chess review`\n\n"
        "🎤 **Make me sing**\n`!arona synth`\n\n"
        "-# Harder chess = bigger number: `!arona chess start 2000`\n"
        "-# Lost the board? `!arona chess board`\n"
        "-# New game: `!arona chess restart` • give up: `!arona chess resign` • end game: `!arona chess stop`\n"
        "-# To sing, I need a song file (.ust .ustx .mid). More: `!arona synth help`\n"
        "-# See instruments: `!arona synth list`"
    )),
    "voice": ("🔊", "Voice", 0, "🔊 Voice", (
        "📞 **Join your voice channel**\n`!arona voice join`\n\n"
        "👋 **Leave**\n`!arona voice leave`\n\n"
        "🗣️ **Say something out loud**\n`!arona tts hello Sensei`\n\n"
        "-# Other language: `!arona tts [lang=en] hello` • `!arona tts` shows the list\n"
        "-# ↑ raises pitch, ↓ lowers it"
    )),
    "me": ("💙", "My stuff", 0, "💙 You and me", (
        "💞 **Our bond + my mood**\n`!arona bond`\n\n"
        "📸 **Our memories**\n`!arona timeline`\n\n"
        "🔗 **Link 2 accounts**\n`!arona link`\n\n"
        "🔢 **Messages left today**\n`!arona quota`\n\n"
        "🗑️ **Delete everything I know about you**\n`!arona forgetme`\n\n"
        "-# Stop game tracking + delete game history: `!arona tracking opt-out` (undo: `opt-in`)"
    )),
    "key": ("🔑", "API key", 1, "🔑 Your own API key", (
        "**You don't need this to chat.**\n"
        "A Gemini key = no daily limit + better model.\n\n"
        "➕ **Add a key**\n`!arona addkey`\n\n"
        "👀 **See your keys** (only you)\n`!arona listkeys`\n\n"
        "❌ **Remove key number 1**\n`!arona removekey 1`\n\n"
        "🤖 **Pick the model**\n`!arona model`\n\n"
        "⚙️ **Settings**\n`!arona settings`\n\n"
        "🌐 **Use another AI (not Gemini)**\n`!arona endpoint`\n\n"
        "-# Advanced: needs an OpenAI-compatible provider"
    )),
    "mod": ("🛠️", "Server admin", 1, "🛠️ For server mods", (
        "📢 **Reply to everything here, no ping**\n`!arona channel add`\nUndo: `!arona channel remove`\n\n"
        "🔇 **Ignore this channel**\n`!arona ignoredchannel add`\nUndo: `!arona ignoredchannel remove`\n\n"
        "🧹 **Forget this channel's chat**\n`!arona clear`\n\n"
        "🚨 **Server got raided? Fix it** (admins)\n`!arona raided`\n\n"
        "-# Needs Manage Channels (clear needs Manage Messages, or use it in DMs)"
    )),
    "more": ("➕", "More", 1, "➕ More", (
        "💬 **Slash command** (if you added me to your account)\n`/arona`\n\n"
        "🔐 **Base64**\n`!arona base64 encode <text>`\n`!arona base64 decode <text>`\n\n"
        "📄 [Privacy](https://arona.hangdongwibu.io/privacy) • "
        "[Terms](https://arona.hangdongwibu.io/tos) • "
        "[GitHub](https://github.com/idoldange/arona-ai)"
    )),
}


def build_help_embed(key: str = "home") -> discord.Embed:
    _, _, _, title, body = PAGES[key]
    return discord.Embed(title=title, description=body, color=_COLOR)


class _HelpButton(discord.ui.Button):
    def __init__(self, key: str, current: str):
        emoji, label, row, _, _ = PAGES[key]
        style = discord.ButtonStyle.primary if key == current else discord.ButtonStyle.secondary
        super().__init__(label=label, emoji=emoji, row=row, style=style, custom_id=f"arona_help:{key}")
        self.key = key

    async def callback(self, interaction: discord.Interaction):
        embed, view = build_help_embed(self.key), HelpView(self.key)
        # On your private copy: flip the page. On the public message: open a private copy,
        # so people don't change the page under each other and the channel stays clean.
        if interaction.message and interaction.message.flags.ephemeral:
            await interaction.response.edit_message(embed=embed, view=view)
        else:
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class HelpView(discord.ui.View):
    def __init__(self, current: str = "home"):
        super().__init__(timeout=None)
        for key in PAGES:
            self.add_item(_HelpButton(key, current))
