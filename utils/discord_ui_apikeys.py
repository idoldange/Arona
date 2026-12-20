import asyncio
import sys
import aiohttp
import discord
from utils import apikeys
from utils.migration_keys import resolve_id

TUTORIAL_URL = "https://youtu.be/PdOuGVz0ZIw?si=MbFpJgD0iy9uHvYU&t=10" #not my vid


class ApiKeyModal(discord.ui.Modal, title="Add Gemini API key(s)"):
    keys_input = discord.ui.TextInput(
        label="Key(s), comma separated",
        style=discord.TextStyle.paragraph,
        max_length=2000,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        # Validation calls the Gemini API, so defer first to avoid the 3s interaction timeout.
        await interaction.response.defer(ephemeral=True, thinking=True)

        user_id = resolve_id(interaction.user.id)
        candidates = apikeys.split_raw_keys(str(self.keys_input.value))
        if not candidates:
            await interaction.followup.send("No keys found in the input.", ephemeral=True)
            return

        async with aiohttp.ClientSession() as session:
            results = await asyncio.gather(*[apikeys.validate_key(session, k) for k in candidates])

        valid_keys = []
        invalid_entries = []  # (key, reason)
        for k, (ok, reason) in zip(candidates, results):
            if ok:
                valid_keys.append(k)
            else:
                # validate_key now only returns ok=False on 400/401/403 (a genuinely
                # bad/revoked key), never on transient errors (429/5xx/timeout) — so
                # showing the full key here is safe, it's already dead and the user
                # is the only one who can see this ephemeral message anyway.
                invalid_entries.append((k, reason))

        total_keys = None
        if valid_keys:
            total_keys = apikeys.add_keys(user_id, ",".join(valid_keys))
            # Newly added key(s) may fix a previously "exhausted" BYOK state (e.g. their old
            # key(s) died, they just pasted in fresh ones) — clear the "route straight to free
            # pool" flag, the remembered fallback model, AND the remembered-working-key index
            # so their next request actually tries the new key(s) from the start instead of
            # skipping past them (or resuming at a now-meaningless index into the old key
            # list) until midnight Pacific.
            #
            # IMPORTANT: the bot process is started as `python -u main.py`, so the running
            # module lives in sys.modules["__main__"], NOT sys.modules["main"]. A plain
            # `import main` here found no "main" entry, silently re-executed main.py as a
            # brand-new, disconnected module, and popped from ITS fresh (empty) dicts —
            # leaving the real, live _BYOK_OWN_KEYS_EXHAUSTED flag untouched. That was the
            # actual bug: adding a key never cleared the exhausted state the running bot was
            # using, so requests kept getting "byok_quota_exhausted" until the midnight
            # Pacific reset. Grabbing sys.modules["__main__"] targets the real running module.
            _main = sys.modules.get("__main__")
            if _main is not None:
                try:
                    _uid = str(user_id)
                    _main._BYOK_OWN_KEYS_EXHAUSTED.pop(_uid, None)
                    _main._BYOK_LAST_WORKING_MODEL.pop(_uid, None)
                    _main._BYOK_LAST_WORKING_KEY_INDEX.pop(_uid, None)
                except Exception:
                    pass

        lines = []
        if valid_keys:
            lines.append(f"Added {len(valid_keys)} key(s). Total: {len(total_keys)}.")
        if invalid_entries:
            lines.append("Rejected (invalid key):")
            for k, reason in invalid_entries:
                lines.append(f"`{k}` - {reason}")

        embed = discord.Embed(
            title="Add key result",
            description="\n".join(lines),
            color=discord.Color.green() if valid_keys and not invalid_entries else discord.Color.red() if invalid_entries and not valid_keys else discord.Color.orange(),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


class ApiKeyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)
        self.add_item(discord.ui.Button(label="How to get a key", style=discord.ButtonStyle.link, url=TUTORIAL_URL))

    @discord.ui.button(label="Enter key(s)", style=discord.ButtonStyle.primary)
    async def enter_key(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ApiKeyModal())


class ListKeysView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(label="Show my keys", style=discord.ButtonStyle.primary)
    async def show_keys(self, interaction: discord.Interaction, button: discord.ui.Button):
        keys = apikeys.get_keys(resolve_id(interaction.user.id))
        if not keys:
            await interaction.response.send_message("You have no keys saved.", ephemeral=True)
            return
        lines = [f"{i}. {apikeys.mask_key(k)}" for i, k in enumerate(keys, start=1)]
        embed = discord.Embed(title="Your keys", description="\n".join(lines), color=discord.Color.blurple())
        embed.set_footer(text="Use !arona removekey <index> to remove one")
        await interaction.response.send_message(embed=embed, ephemeral=True)


def build_addkey_embed() -> tuple[discord.Embed, "ApiKeyView"]:
    embed = discord.Embed(
        title="Add your own Gemini API key",
        description=(
            "Enter your key(s) below to skip the daily free-tier limit and run on a better model (don't worry, it's free).\n"
            "Multiple keys can be entered, comma separated. New keys are added to your existing ones."
        ),
        color=discord.Color.blurple(),
    )
    return embed, ApiKeyView()


def build_listkeys_embed() -> tuple[discord.Embed, "ListKeysView"]:
    embed = discord.Embed(
        title="Your API keys",
        description="Click below to view your saved keys (only visible to you).",
        color=discord.Color.blurple(),
    )
    return embed, ListKeysView()


MODEL_PAGE_SIZE = 25
MODEL_VIEW_TIMEOUT = 120


def _clear_byok_model_override(user_id):
    """Drop the in-memory 429-fallback override so the new choice takes effect right away.
    The bot runs as __main__ (see ApiKeyModal), so grab it from sys.modules."""
    _main = sys.modules.get("__main__")
    if _main is not None:
        try:
            _main._BYOK_LAST_WORKING_MODEL.pop(str(user_id), None)
        except Exception:
            pass


class ModelSelectView(discord.ui.View):
    def __init__(self, discord_user_id: int, models: list[str], current: "str | None"):
        super().__init__(timeout=MODEL_VIEW_TIMEOUT)
        self.discord_user_id = discord_user_id
        self.user_id = resolve_id(discord_user_id)
        self.models = models
        self.current = current
        self.page = 0
        self.pages = max(1, (len(models) + MODEL_PAGE_SIZE - 1) // MODEL_PAGE_SIZE)
        self.message = None  # set by the sender so on_timeout can disable the view
        self._rebuild()

    def build_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="Choose your Gemini model",
            description=(
                f"Current: `{self.current or 'Default (auto)'}`\n"
                "Pick a model below. If your chosen model gets rate-limited, Arona will tell you "
                "instead of silently switching — run `!arona model` again to pick another one."
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=f"Page {self.page + 1}/{self.pages} • {len(self.models)} models available")
        return embed

    def _rebuild(self):
        self.clear_items()
        start = self.page * MODEL_PAGE_SIZE
        chunk = self.models[start:start + MODEL_PAGE_SIZE]
        select = discord.ui.Select(
            placeholder="Select a model...",
            options=[discord.SelectOption(label=m[:100], value=m, default=(m == self.current)) for m in chunk],
            row=0,
        )
        select.callback = self._on_select
        self.add_item(select)

        prev_btn = discord.ui.Button(label="Prev", style=discord.ButtonStyle.secondary, disabled=self.page == 0, row=1)
        prev_btn.callback = self._on_prev
        next_btn = discord.ui.Button(label="Next", style=discord.ButtonStyle.secondary, disabled=self.page >= self.pages - 1, row=1)
        next_btn.callback = self._on_next
        reset_btn = discord.ui.Button(label="Reset to default", style=discord.ButtonStyle.danger, disabled=self.current is None, row=1)
        reset_btn.callback = self._on_reset
        if self.pages > 1:
            self.add_item(prev_btn)
            self.add_item(next_btn)
        self.add_item(reset_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message("This menu belongs to someone else. Run `!arona model` yourself.", ephemeral=True)
            return False
        return True

    async def _on_prev(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        self._rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _on_next(self, interaction: discord.Interaction):
        self.page = min(self.pages - 1, self.page + 1)
        self._rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _finish(self, interaction: discord.Interaction, text: str):
        for item in self.children:
            item.disabled = True
        embed = discord.Embed(title="Model updated", description=text, color=discord.Color.green())
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    async def _on_select(self, interaction: discord.Interaction):
        model = interaction.data["values"][0]
        apikeys.set_model_pref(self.user_id, model)
        _clear_byok_model_override(self.user_id)
        await self._finish(interaction, f"Arona will now use `{model}` for you.")

    async def _on_reset(self, interaction: discord.Interaction):
        apikeys.clear_model_pref(self.user_id)
        _clear_byok_model_override(self.user_id)
        await self._finish(interaction, "Back to the default model (auto fallback enabled).")

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass