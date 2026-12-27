"""`!arona link`: connect two Discord accounts with buttons, so the key is never typed into chat."""
import discord

from console import console
from utils.migration_keys import get_or_create_key, link_account, unlink_account, is_linked


def build_link_embed() -> discord.Embed:
    return discord.Embed(
        title="🔗 Link 2 accounts",
        description=(
            "Both accounts will share the same memories.\n\n"
            "1️⃣ On your **old** account: press **Get my key**\n"
            "2️⃣ On your **new** account: press **Enter old key**\n\n"
            "-# Never show your key to anyone."
        ),
        color=discord.Color(0x89C4F4),
    )


class _LinkModal(discord.ui.Modal, title="Link to your old account"):
    old_id = discord.ui.TextInput(label="Old account ID", max_length=25)
    old_key = discord.ui.TextInput(label="Old account key", max_length=64)

    def __init__(self, deps: dict):
        super().__init__()
        self.deps = deps

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)  # merging can take a while
        try:
            result = await link_account(
                interaction.user.id, str(self.old_id.value).strip(), str(self.old_key.value).strip(), **self.deps)
        except Exception as e:
            console.log(f"[Link] failed: {e}", "ERROR")
            result = "Sorry, linking failed."
        await interaction.followup.send(result, ephemeral=True)


class LinkView(discord.ui.View):
    """Every button acts on whoever presses it, so anyone can use the same message."""

    def __init__(self, **deps):
        super().__init__(timeout=600)
        self.deps = deps  # passed straight to link_account

    @discord.ui.button(label="Get my key", emoji="🔑")
    async def get_key(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = interaction.user.id
        await interaction.response.send_message(
            f"Type these on your **new** account:\nID:\n```\n{user_id}\n```Key:\n```\n{get_or_create_key(user_id)}\n```",
            ephemeral=True)

    @discord.ui.button(label="Enter old key", emoji="📥", style=discord.ButtonStyle.primary)
    async def enter_key(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(_LinkModal(self.deps))

    @discord.ui.button(label="Unlink", emoji="✂️", style=discord.ButtonStyle.danger)
    async def unlink(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_linked(interaction.user.id):
            await interaction.response.send_message("This account isn't linked.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await unlink_account(interaction.user.id, self.deps["memory"], self.deps["bank"])
        await interaction.followup.send(result, ephemeral=True)
