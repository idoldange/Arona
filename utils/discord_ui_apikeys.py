import asyncio
import sys
import aiohttp
import discord
from urllib.parse import urlsplit
from config import ADMINS
from utils import apikeys, openai_compat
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
                "instead of silently switching — run `!arona model` again to pick another one.\n\n"
                "### 🌐 Not Gemini?\nType `!arona endpoint` → **Add endpoint**"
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


async def build_gemini_model_view(discord_user_id: int) -> "ModelSelectView | None":
    """The `!arona model` dropdown. None if the user can't pick a model or the list can't be fetched."""
    user_id = resolve_id(discord_user_id)
    keys = apikeys.get_keys(user_id)
    if not keys and discord_user_id in ADMINS:
        # admins without their own key borrow the shared pool, which only the running main.py has parsed
        keys = list(getattr(sys.modules.get("__main__"), "GEMINI_API_KEY", []))[:3]
    if not keys:
        return None
    async with aiohttp.ClientSession() as session:
        models, _ = await apikeys.list_models(session, keys)
    if not models:
        return None
    return ModelSelectView(discord_user_id, models, apikeys.get_model_pref(user_id))


class EndpointModal(discord.ui.Modal, title="Custom OpenAI-compatible endpoint"):
    base_url = discord.ui.TextInput(label="Base URL", placeholder="https://openrouter.ai/api/v1", max_length=300)
    api_key = discord.ui.TextInput(label="API key", required=False, max_length=500)
    models = discord.ui.TextInput(label="Model name(s), empty = auto detect", required=False, max_length=500)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        user_id = resolve_id(interaction.user.id)
        try:
            base_url = openai_compat.normalize_base_url(str(self.base_url.value))
        except ValueError as e:
            await interaction.followup.send(str(e), ephemeral=True)
            return
        key = str(self.api_key.value).strip()
        names = list(dict.fromkeys(m.strip() for m in str(self.models.value).split(",") if m.strip()))[:10]
        if not names:
            await self._auto_detect(interaction, user_id, base_url, key)
            return
        results = await asyncio.gather(*[openai_compat.probe(base_url, key, m) for m in names])
        working = {m: caps for m, (caps, _) in zip(names, results) if caps}
        lines = [f"`{m}`: {reason[:300]}" for m, (caps, reason) in zip(names, results) if not caps]
        if working:
            apikeys.add_endpoint(user_id, base_url, key, working)
            lines.insert(0, f"Saved {len(working)} model(s). Arona now chats through your endpoint.\n"
                            "Use `!arona endpoint` to switch model, add another endpoint, or go back to Gemini default.")
        else:
            lines.insert(0, "Nothing saved, no model answered:")
        await interaction.followup.send("\n".join(lines)[:2000], ephemeral=True)

    async def _auto_detect(self, interaction: discord.Interaction, user_id: int, base_url: str, key: str):
        models, error = await openai_compat.list_models(base_url, key)
        if error:
            await interaction.followup.send(f"Couldn't detect models ({error}). Check the URL or type the model name.", ephemeral=True)
            return
        # /models may be public, so test a few models to check the key and pick a working one.
        working, reason = None, None
        for name in list(models)[:3]:
            caps, reason = await openai_compat.probe(base_url, key, name)
            if caps:
                working = name
                models = {name: caps, **{m: c for m, c in models.items() if m != name}}
                break
            if reason.startswith(("HTTP 401", "HTTP 403")):
                await interaction.followup.send(f"Nothing saved, the provider refused the key ({reason[:300]}).", ephemeral=True)
                return
        apikeys.add_endpoint(user_id, base_url, key, models)
        note = (f"Active: `{working}`." if working else
                f"None of the first models answered ({str(reason)[:200]}), so pick one that works.")
        view = EndpointView(interaction.user.id)
        await interaction.followup.send(f"Found {len(models)} model(s). {note}",
                                        embed=view.build_embed(), view=view, ephemeral=True)


class EndpointView(discord.ui.View):
    """Manage a user's endpoint profiles: active endpoint/Gemini default, model, caps."""

    def __init__(self, discord_user_id: int):
        super().__init__(timeout=300)
        self.discord_user_id = discord_user_id
        self.user_id = resolve_id(discord_user_id)
        self.page = 0
        ep = apikeys.get_endpoint(self.user_id)
        if ep and ep["models"]:
            self.page = ep["models"].index(ep["model"]) // MODEL_PAGE_SIZE if ep["model"] in ep["models"] else 0
        self._rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message("This menu isn't yours. Run `!arona endpoint` yourself.", ephemeral=True)
            return False
        return True

    @staticmethod
    def _host(base_url: str) -> str:
        return urlsplit(base_url).hostname or base_url

    def build_embed(self) -> discord.Embed:
        ep = apikeys.get_endpoint(self.user_id)
        profiles = apikeys.list_endpoints(self.user_id)
        if ep:
            enabled = ", ".join(c for c, on in ep["caps"].items() if on) or "text only"
            text = (f"Active: custom endpoint\nHost: `{self._host(ep['base_url'])}`\n"
                    f"Model: `{ep['model']}`\nEnabled: {enabled}\n")
        else:
            text = "Active: **Gemini default** — Arona uses Gemini with your normal key/quota.\n"
        if profiles:
            lines = []
            for p in profiles[:15]:
                marker = " (active)" if p["active"] else ""
                lines.append(f"• `{self._host(p['base_url'])}` — `{p['model']}`{marker}")
            text += "\nSaved endpoints:\n" + "\n".join(lines)
            if len(profiles) > 15:
                text += f"\n… and {len(profiles) - 15} more"
        else:
            text += ("\nNo saved endpoints. Add an OpenAI-compatible endpoint to chat through your own model.\n"
                     "Your messages, channel context and Arona's memory of you are sent to that provider.")
        return discord.Embed(title="Custom endpoints", description=text[:4000], color=discord.Color.blurple())

    def _rebuild(self):
        self.clear_items()
        ep = apikeys.get_endpoint(self.user_id)
        profiles = apikeys.list_endpoints(self.user_id)

        async def open_modal(interaction):
            await interaction.response.send_modal(EndpointModal())

        if profiles:
            options = [discord.SelectOption(
                label="Gemini default", value="default",
                description="Turn off custom endpoint; keeps saved profiles",
                default=(ep is None))]
            for p in profiles[:24]:
                desc = p["model"][:100]
                if p["active"]:
                    desc = ("Active · " + desc)[:100]
                options.append(discord.SelectOption(
                    label=self._host(p["base_url"])[:100], value=str(p["id"]),
                    description=desc, default=p["active"]))
            pick_active = discord.ui.Select(placeholder="Active endpoint", options=options)

            async def switch(interaction):
                val = pick_active.values[0]
                if val == "default":
                    apikeys.set_active_endpoint(self.user_id, None)
                    await self._to_gemini(interaction)
                    return
                else:
                    apikeys.set_active_endpoint(self.user_id, int(val))
                    new_ep = apikeys.get_endpoint(self.user_id)
                    self.page = (new_ep["models"].index(new_ep["model"]) // MODEL_PAGE_SIZE
                                 if new_ep and new_ep["model"] in new_ep["models"] else 0)
                await self._refresh(interaction)

            pick_active.callback = switch
            self.add_item(pick_active)

        if ep:
            pages = max(1, (len(ep["models"]) + MODEL_PAGE_SIZE - 1) // MODEL_PAGE_SIZE)
            self.page = max(0, min(self.page, pages - 1))
            start = self.page * MODEL_PAGE_SIZE
            model = discord.ui.Select(placeholder=f"Active model (page {self.page + 1}/{pages})", options=[
                discord.SelectOption(label=m[:100], value=str(i), default=(m == ep["model"]))
                for i, m in enumerate(ep["models"][start:start + MODEL_PAGE_SIZE], start)])

            async def pick(interaction):
                apikeys.set_endpoint_model(self.user_id, ep["models"][int(model.values[0])], ep["id"])
                await self._refresh(interaction)

            model.callback = pick
            self.add_item(model)

            caps = discord.ui.Select(placeholder="What this model supports", min_values=0,
                                     max_values=len(openai_compat.CAPABILITIES), options=[
                discord.SelectOption(label=c, value=c, default=ep["caps"].get(c, False))
                for c in openai_compat.CAPABILITIES])

            async def set_caps(interaction):
                apikeys.set_endpoint_caps(self.user_id, ep["model"], caps.values, ep["id"])
                await self._refresh(interaction)

            caps.callback = set_caps
            self.add_item(caps)

        setup = discord.ui.Button(label="Add endpoint", style=discord.ButtonStyle.primary)
        setup.callback = open_modal
        self.add_item(setup)

        if ep and len(ep["models"]) > MODEL_PAGE_SIZE:
            pages = (len(ep["models"]) + MODEL_PAGE_SIZE - 1) // MODEL_PAGE_SIZE
            for label, step in (("Prev models", -1), ("Next models", 1)):
                async def turn(interaction, step=step):
                    self.page += step
                    await self._refresh(interaction)

                nav = discord.ui.Button(label=label, disabled=not 0 <= self.page + step < pages)
                nav.callback = turn
                self.add_item(nav)

        if ep:
            async def open_background(interaction):
                view = BackgroundView(self.discord_user_id)
                await interaction.response.send_message(view.text(), view=view, ephemeral=True)

            background = discord.ui.Button(label="Background model")
            background.callback = open_background
            self.add_item(background)

        # Always shown; disabled on Gemini default, which can't be deleted.
        delete = discord.ui.Button(label="Delete profile", style=discord.ButtonStyle.danger, disabled=ep is None)

        async def remove(interaction):
            apikeys.remove_endpoint(self.user_id, ep["id"])
            self.page = 0
            if apikeys.get_endpoint(self.user_id) is None:
                await self._to_gemini(interaction)
            else:
                await self._refresh(interaction)

        delete.callback = remove
        self.add_item(delete)

    async def _refresh(self, interaction: discord.Interaction):
        self._rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _to_gemini(self, interaction: discord.Interaction):
        """Back on Gemini: swap this menu for the model dropdown right away."""
        await interaction.response.defer()  # fetching the model list can take over 3s
        view = await build_gemini_model_view(self.discord_user_id)
        if view is None:  # no own key, or the list failed: just show the endpoint menu again
            self._rebuild()
            await interaction.edit_original_response(embed=self.build_embed(), view=self)
            return
        self.stop()
        view.message = await interaction.edit_original_response(embed=view.build_embed(), view=view)


class BackgroundView(discord.ui.View):
    """Pick the model that writes summaries and personalization for the active profile."""

    def __init__(self, discord_user_id: int):
        super().__init__(timeout=300)
        self.user_id = resolve_id(discord_user_id)
        self.page = 0
        self._rebuild()

    def text(self) -> str:
        current = apikeys.get_background(self.user_id)
        name = current["model"] if current else "Gemini (default)"
        return (f"Background model: `{name}`\nIt writes channel summaries and your personalization. "
                "Calls are billed to your endpoint key; Gemini takes over if it fails.")

    def _rebuild(self):
        self.clear_items()
        ep = apikeys.get_endpoint(self.user_id)
        if not ep:
            return
        current = apikeys.get_background(self.user_id)
        models = ep["models"]
        size = MODEL_PAGE_SIZE - 1  # one option is Gemini
        pages = max(1, (len(models) + size - 1) // size)
        start = self.page * size
        options = [discord.SelectOption(label="Gemini (default)", value="-", default=current is None)]
        options += [discord.SelectOption(label=m[:100], value=str(i), default=bool(current) and m == current["model"])
                    for i, m in enumerate(models[start:start + size], start)]
        select = discord.ui.Select(placeholder=f"Background model (page {self.page + 1}/{pages})", options=options)

        async def pick(interaction):
            value = select.values[0]
            apikeys.set_background_model(ep["id"], None if value == "-" else models[int(value)])
            await self._refresh(interaction)

        select.callback = pick
        self.add_item(select)
        if pages > 1:
            for label, step in (("Prev", -1), ("Next", 1)):
                async def turn(interaction, step=step):
                    self.page += step
                    await self._refresh(interaction)

                nav = discord.ui.Button(label=label, disabled=not 0 <= self.page + step < pages)
                nav.callback = turn
                self.add_item(nav)

    async def _refresh(self, interaction: discord.Interaction):
        self._rebuild()
        await interaction.response.edit_message(content=self.text(), view=self)
