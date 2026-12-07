"""
utils/discord_ui_timeline.py
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Discord UI for Memory Lane: paginated embed, author-locked buttons, clear flow.
All user-facing strings are English.
"""

from __future__ import annotations

import math

import discord

from utils import timeline

TEXT_EMPTY = "No memories yet. Talk to me a little, Sensei — I'll remember the good parts. 🌱"
TEXT_USAGE = "Usage: !arona timeline [page | clear]"
TEXT_NOT_YOURS = "This timeline isn't yours to browse, Sensei."
TEXT_CLOSED = "Timeline closed. 🎀"
TEXT_CLEAR_TITLE = "Clear your timeline?"
TEXT_CLEAR_BODY = "This will permanently delete all {n} moments. This cannot be undone."
TEXT_CLEAR_DONE = "Your timeline has been cleared. Let's make new memories, Sensei."
TEXT_CLEAR_CANCEL = "Okay, keeping every one of them. 🎀"
TEXT_NOTHING_TO_CLEAR = "Your timeline is already empty, Sensei."
TEXT_BAD_PAGE = "That page doesn't exist. Try a page between 1 and {total}."
TEXT_LOAD_FAILED = "I couldn't load your timeline. Please try again in a moment."
TEXT_RESET_HINT = "!arona timeline clear to reset"


def _footer(page: int, total_pages: int, total: int) -> str:
    unit = "moment" if total == 1 else "moments"
    return f"Page {page + 1}/{total_pages} · {total} {unit} · {TEXT_RESET_HINT}"


async def get_page(user, page: int = 0):
    """Return (embed, page_index, total_pages) for a user's timeline."""
    total = await timeline.count_moments(user.id)
    total_pages = max(1, math.ceil(total / timeline.PAGE_SIZE))
    page = max(0, min(int(page), total_pages - 1))

    moments = await timeline.get_moments(
        user.id, limit=timeline.PAGE_SIZE, offset=page * timeline.PAGE_SIZE
    )

    if total == 0:
        description = TEXT_EMPTY
    else:
        description = "\n\n".join(timeline.format_moment(m) for m in moments)

    embed = discord.Embed(
        title=f"Arona's Memory Lane — {getattr(user, 'display_name', 'Sensei')}",
        description=description,
        color=discord.Color.from_rgb(255, 183, 197),
    )
    embed.set_footer(text=_footer(page, total_pages, total))
    return embed, page, total_pages


class TimelineView(discord.ui.View):
    """Pagination view. Prev/Next lock at the first/last page; only the author can use it."""

    def __init__(self, author_id: int, page: int, total_pages: int):
        super().__init__(timeout=180)
        self.author_id = int(author_id)
        self.page = int(page)
        self.total_pages = max(1, int(total_pages))
        self.message = None

        self.prev_button = discord.ui.Button(
            label="◀ Prev",
            style=discord.ButtonStyle.secondary,
            disabled=self.page <= 0,
        )
        self.next_button = discord.ui.Button(
            label="Next ▶",
            style=discord.ButtonStyle.secondary,
            disabled=self.page >= self.total_pages - 1,
        )
        self.close_button = discord.ui.Button(
            label="Close",
            style=discord.ButtonStyle.secondary,
        )
        self.prev_button.callback = self._prev
        self.next_button.callback = self._next
        self.close_button.callback = self._close
        self.add_item(self.prev_button)
        self.add_item(self.next_button)
        self.add_item(self.close_button)

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(TEXT_NOT_YOURS, ephemeral=True)
            return False
        return True

    def _sync_buttons(self) -> None:
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    async def _show(self, interaction: discord.Interaction, page: int) -> None:
        try:
            embed, self.page, self.total_pages = await get_page(interaction.user, page)
        except Exception:
            await interaction.response.send_message(TEXT_LOAD_FAILED, ephemeral=True)
            return
        self._sync_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    async def _prev(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        if self.page <= 0:
            return
        await self._show(interaction, self.page - 1)

    async def _next(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        if self.page >= self.total_pages - 1:
            return
        await self._show(interaction, self.page + 1)

    async def _close(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.edit_message(content=TEXT_CLOSED, embed=None, view=None)

    async def on_timeout(self) -> None:
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


class ClearConfirmView(discord.ui.View):
    """Two-step confirmation before wiping a user's timeline."""

    def __init__(self, author_id: int):
        super().__init__(timeout=120)
        self.author_id = int(author_id)

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(TEXT_NOT_YOURS, ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Delete everything", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        try:
            await timeline.clear_moments(self.author_id)
        except Exception:
            await interaction.response.send_message(TEXT_LOAD_FAILED, ephemeral=True)
            return
        await interaction.response.edit_message(
            content=TEXT_CLEAR_DONE, embed=None, view=None
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        await interaction.response.edit_message(
            content=TEXT_CLEAR_CANCEL, embed=None, view=None
        )
