"""Per-user generation settings (`!arona settings`): storage, payload changes and the Discord menu."""
import json

import discord

from utils import apikeys
from utils.migration_keys import resolve_id

# name -> (menu placeholder, [(label, value)]); value None = keep the bot's normal behaviour
OPTIONS = {
    "reasoning": ("Reasoning level", [("Default", None), ("Off", "off"), ("Minimal", "minimal"),
                                      ("Low", "low"), ("Medium", "medium"), ("High", "high"), ("Extra high", "xhigh")]),
    "show_reasoning": ("Send reasoning to Discord", [("Default", None), ("Always", "on"), ("Never", "off")]),
    "temperature": ("Temperature", [("Default", None), ("0.3", 0.3), ("0.7", 0.7), ("1.0", 1.0), ("1.3", 1.3)]),
    "max_output": ("Max output tokens", [("Default", None), ("1024", 1024), ("4096", 4096),
                                         ("16384", 16384), ("65536", 65536)]),
}
_BUDGETS = {"off": 0, "minimal": 512, "low": 1024, "medium": 8192, "high": 24576, "xhigh": 24576}  # Gemini 2.5


def _conn():
    c = apikeys._conn()
    c.execute("CREATE TABLE IF NOT EXISTS user_settings (user_id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
    return c


def get(user_id) -> dict:
    with _conn() as c:
        row = c.execute("SELECT data FROM user_settings WHERE user_id=?", (user_id,)).fetchone()
    return json.loads(row[0]) if row else {}


def put(user_id, name: str, value):
    data = get(user_id)
    if value is None:
        data.pop(name, None)
    else:
        data[name] = value
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO user_settings VALUES (?,?)", (user_id, json.dumps(data)))


def delete(user_id):
    with _conn() as c:
        c.execute("DELETE FROM user_settings WHERE user_id=?", (user_id,))


def thinking_level(model: str, effort: str) -> str:
    """Closest thinkingLevel the Gemini 3+ model accepts (unsupported levels return HTTP 400)."""
    model = model.removeprefix("models/")
    has_minimal = "flash-lite" in model or model.startswith(("gemini-3.6-flash", "gemini-3-flash", "gemini-helium"))
    if effort in ("off", "minimal"):
        return "minimal" if has_minimal else "low"
    if effort == "xhigh" and not model.startswith(("gemini-4-neon", "gemini-4-hydrogen", "gemini-helium")):
        return "high"
    if effort == "medium" and model.startswith("gemini-3-pro"):
        return "high"
    return effort


def apply(payload: dict, settings: dict, model: str, custom: bool, thinking_allowed: bool, retrying: bool):
    """Apply a user's settings to a Gemini-shaped payload (custom = goes to their own endpoint)."""
    if not settings:
        return
    gen = payload["generationConfig"]
    if "temperature" in settings and not retrying:  # malformed retries lower it on purpose
        gen["temperature"] = settings["temperature"]
    if "max_output" in settings:
        gen["maxOutputTokens"] = settings["max_output"]
    effort = settings.get("reasoning")
    if custom:
        if effort:
            gen["reasoningEffort"] = "none" if effort == "off" else effort
        return
    if not thinking_allowed:
        return
    config = dict(gen.get("thinkingConfig") or {})
    if effort:
        config.pop("thinkingBudget", None)
        config.pop("thinkingLevel", None)
        if model.removeprefix("models/").startswith("gemini-2.5"):
            budget = _BUDGETS[effort]
            config["thinkingBudget"] = max(budget, 128) if "pro" in model else budget  # 2.5 Pro can't turn off
        else:
            config["thinkingLevel"] = thinking_level(model, effort)
    if "show_reasoning" in settings:
        config["includeThoughts"] = settings["show_reasoning"] == "on"
    if config:
        gen["thinkingConfig"] = config


class SettingsView(discord.ui.View):
    def __init__(self, discord_user_id: int):
        super().__init__(timeout=300)
        self.discord_user_id = discord_user_id
        self.user_id = resolve_id(discord_user_id)
        self._rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message("This menu isn't yours. Run `!arona settings` yourself.", ephemeral=True)
            return False
        return True

    def build_embed(self) -> discord.Embed:
        current = get(self.user_id)
        lines = [f"{title}: `{next((l for l, v in opts if v == current.get(name)), current.get(name))}`"
                 for name, (title, opts) in OPTIONS.items()]
        embed = discord.Embed(title="Your settings", description="\n".join(lines), color=discord.Color.blurple())
        embed.set_footer(text="Values a model doesn't support are ignored.")
        return embed

    def _rebuild(self):
        self.clear_items()
        current = get(self.user_id)
        for name, (title, opts) in OPTIONS.items():
            select = discord.ui.Select(placeholder=title, options=[
                discord.SelectOption(label=f"{title}: {label}", value=str(i), default=(value == current.get(name)))
                for i, (label, value) in enumerate(opts)])

            async def pick(interaction, name=name, opts=opts, select=select):
                put(self.user_id, name, opts[int(select.values[0])][1])
                self._rebuild()
                await interaction.response.edit_message(embed=self.build_embed(), view=self)

            select.callback = pick
            self.add_item(select)
