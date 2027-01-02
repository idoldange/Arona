"""`!arona chess review`: summary with a graph, then one mistake per page."""
from io import BytesIO

import discord

from console import console
from games import chess_review

_COLOR = discord.Color(0x89C4F4)


def build_page(review: dict, page: int) -> "tuple[discord.Embed, discord.File]":
    """page -1 = summary, otherwise an index into review['mistakes']."""
    if page < 0:
        embed = discord.Embed(
            title="📊 Game review",
            description=(f"**{review['result']}**\n*Arona: {review['tip']}*\n\n"
                         f"{chess_review.side_line(review, 'white')}\n\n{chess_review.side_line(review, 'black')}"
                         + ("\n\n**Press ▶ to see the mistakes**" if review["mistakes"] else "")),
            color=_COLOR)
        png, name = chess_review.graph_png(review), "graph.png"
    else:
        index = review["mistakes"][page]
        p = review["plies"][index]
        dots = "." if p["side"] == "white" else "..."
        text = f"## {p['text']}\n🔴 Played: **{p['san']}**"
        if p.get("best_text"):
            text += f"\n🟢 Better: **{p['best_text']}** ({p['best_san']})"
        embed = discord.Embed(title=f"{p['emoji']} {p['word']} • {p['side'].title()}, move {p['number']}{dots}",
                              description=text, color=_COLOR)
        embed.set_footer(text=f"Mistake {page + 1}/{len(review['mistakes'])}")
        png, name = chess_review.position_png(review, index), "position.png"
    embed.set_image(url=f"attachment://{name}")
    return embed, discord.File(BytesIO(png), filename=name)


class ReviewPages(discord.ui.View):
    def __init__(self, review: dict, page: int = -1):
        super().__init__(timeout=900)
        self.review, self.page = review, page
        self._sync()

    def _sync(self):
        self.prev.disabled = self.page < 0
        self.next.disabled = self.page >= len(self.review["mistakes"]) - 1
        self.home.disabled = self.page < 0

    async def _show(self, interaction: discord.Interaction, page: int):
        self.page = page
        self._sync()
        embed, file = build_page(self.review, page)
        await interaction.response.edit_message(embed=embed, attachments=[file], view=self)

    @discord.ui.button(label="Back", emoji="◀️")
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show(interaction, self.page - 1)

    @discord.ui.button(label="Next mistake", emoji="▶️", style=discord.ButtonStyle.primary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show(interaction, self.page + 1)

    @discord.ui.button(label="Summary", emoji="📊")
    async def home(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._show(interaction, -1)

    @discord.ui.button(label="Export PGN", emoji="📄", style=discord.ButtonStyle.secondary, row=1)
    async def export_pgn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await _send_pgn_ephemeral(interaction, "last")
        except Exception as e:
            console.log(f"[ChessPGN] review export failed: {e}", "ERROR")
            await interaction.followup.send("Sorry, I couldn't export the PGN.", ephemeral=True)


async def _send_pgn_ephemeral(interaction: discord.Interaction, scope: str = "auto"):
    from games.chess import chess_manager
    from games import chess_pgn
    record = chess_manager.get_pgn_record(interaction.channel_id, scope)
    if not record or not record.get("moves"):
        await interaction.followup.send("No chess game with moves to export here.", ephemeral=True)
        return
    white_name, black_name = await chess_pgn.names_for_record(
        record, getattr(interaction, "guild", None), interaction.client)
    pgn_text = chess_pgn.build_pgn(
        record, white_name=white_name, black_name=black_name,
        site=chess_pgn.site_label(getattr(interaction, "guild", None), getattr(interaction, "channel", None)))
    filename = chess_pgn.pgn_filename(record, white_name, black_name)
    await interaction.followup.send(
        content=f"♟️ **{filename}** — {white_name} vs {black_name}",
        file=discord.File(BytesIO(pgn_text.encode("utf-8")), filename=filename),
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def make_review(channel_id) -> "tuple[discord.Embed, discord.File, ReviewPages]":
    review = await chess_review.build_review(chess_review.get_record(channel_id))
    embed, file = build_page(review, -1)
    return embed, file, ReviewPages(review)


class ReviewButton(discord.ui.Button):
    """Persistent: keeps working after a restart. The review is private to whoever presses it."""

    def __init__(self, row: "int | None" = None):
        super().__init__(label="Review game", emoji="📊", style=discord.ButtonStyle.primary,
                         custom_id="arona_chess_review", row=row)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            embed, file, view = await make_review(interaction.channel_id)
            await interaction.followup.send(embed=embed, file=file, view=view, ephemeral=True)
        except chess_review.ReviewError as e:
            await interaction.followup.send(str(e), ephemeral=True)
        except Exception as e:
            console.log(f"[ChessReview] failed: {e}", "ERROR")
            await interaction.followup.send("Sorry, I couldn't make the review.", ephemeral=True)


class ExportPgnButton(discord.ui.Button):
    """Persistent: sends the current/last game as a .pgn file, private to the clicker."""

    def __init__(self, row: "int | None" = None):
        super().__init__(label="Export PGN", emoji="📄", style=discord.ButtonStyle.secondary,
                         custom_id="arona_chess_export_pgn", row=row)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await _send_pgn_ephemeral(interaction, "auto")
        except Exception as e:
            console.log(f"[ChessPGN] button export failed: {e}", "ERROR")
            await interaction.followup.send("Sorry, I couldn't export the PGN.", ephemeral=True)


class ReviewStartView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(ReviewButton())
        self.add_item(ExportPgnButton())
