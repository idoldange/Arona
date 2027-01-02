"""
Interactive chess board for Discord: click-to-select-piece, click-to-select-
destination, highlighted squares — like chess.com — instead of typing
`!arona chess move <uci>` or going through the Gemini model.

Everything happens via interaction.response.edit_message() on the ORIGINAL
board message, so playing a game never spams new messages into the channel.

Discord hard-caps a Select at 25 options and a View at 5 action rows, so this
uses a two-step picker (from-square select -> to-square select -> optional
promotion-piece select) instead of one big 64-button grid, which wouldn't fit.
"""
import json
import os
from io import BytesIO

import chess
import discord

from console import console
from games.chess import chess_manager
from games.chess_style import warmup as chess_warmup
from utils.discord_ui_review import ReviewButton, ReviewStartView, ExportPgnButton

# Persisted board messages: {channel_id: message_id} of the latest interactive
# board per channel. Lets us re-attach fresh ChessBoardViews after a bot restart
# — the View instances themselves only live in memory, so without this the
# dropdowns on old board messages would die with the process.
CHESS_BOARD_MESSAGES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "games", "chess_board_messages.json",
)


def _load_board_messages() -> dict:
    try:
        if os.path.exists(CHESS_BOARD_MESSAGES_FILE):
            with open(CHESS_BOARD_MESSAGES_FILE, "r") as f:
                return json.load(f) or {}
    except Exception as e:
        console.log(f"Error loading chess board messages: {e}", "WARN")
    return {}


def _save_board_messages(data: dict):
    try:
        os.makedirs(os.path.dirname(CHESS_BOARD_MESSAGES_FILE), exist_ok=True)
        with open(CHESS_BOARD_MESSAGES_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        console.log(f"Error saving chess board messages: {e}", "WARN")


def remember_board_message(channel_id: int, message_id: int):
    """Track the latest interactive board message for a channel."""
    data = _load_board_messages()
    data[str(channel_id)] = message_id
    _save_board_messages(data)


def forget_board_message(channel_id: int):
    data = _load_board_messages()
    if str(channel_id) in data:
        del data[str(channel_id)]
        _save_board_messages(data)


def get_saved_board_message(channel_id: int) -> int | None:
    raw = _load_board_messages().get(str(channel_id))
    return int(raw) if raw else None


async def restore_board_views(client: discord.Client):
    """
    Re-attach fresh ChessBoardViews to the latest saved board message per
    channel after a bot restart. The View instances are in-memory only, so this
    revives the dropdowns/buttons on boards sent by a previous bot process.
    """
    data = _load_board_messages()
    restored = 0
    for channel_id_str, message_id in data.items():
        channel_id = int(channel_id_str)
        try:
            channel = client.get_channel(channel_id)
            if channel is None:
                channel = await client.fetch_channel(channel_id)
            message = await channel.fetch_message(int(message_id))
        except Exception as e:
            console.log(f"[ChessBoard] Could not restore board in {channel_id}: {e}", "WARN")
            forget_board_message(channel_id)
            continue
        mode = "pvp" if chess_manager.is_pvp_game(channel_id) else "engine"
        view = ChessBoardView(channel_id, mode=mode)
        view.message = message
        try:
            await message.edit(view=view)
            restored += 1
        except Exception as e:
            console.log(f"[ChessBoard] Failed to re-attach view in {channel_id}: {e}", "WARN")
            forget_board_message(channel_id)
    if restored:
        console.log(f"[ChessBoard] Restored {restored} interactive board(s) after restart", "INFO")

PIECE_SYMBOLS = {
    'P': '♙', 'N': '♘', 'B': '♗', 'R': '♖', 'Q': '♕', 'K': '♔',
    'p': '♟', 'n': '♞', 'b': '♝', 'r': '♜', 'q': '♛', 'k': '♚',
}

PROMO_LABELS = {
    'q': ("Queen", '♕'), 'r': ("Rook", '♖'), 'b': ("Bishop", '♗'), 'n': ("Knight", '♘'),
}


def _board_file(channel_id, **kwargs) -> discord.File:
    png = chess_manager.get_board_image_bytes(channel_id, **kwargs)
    return discord.File(BytesIO(png), filename="chess_board.png")


# Cache of the live board message object per channel. The view attached to it
# dies on game over, but the message mustsurvive so the next game can be pushed
# onto the very same message instead of silently dropping all updates.
_board_message_cache: dict = {}


async def refresh_channel_board(channel_id: int, content: str = None) -> bool:
    """
    Push the current board state to the live interactive board message for this
    channel. Called by the Activity backend (arona/activity/server.py) every time
    a move/resign/undo happens on the web board, so the Discord and web boards
    never diverge.
    - Game still running: attach a live ChessBoardView with a fresh PNG and
      (optional) status text. If the previous view was stopped (game ended the
      last time around), a brand-new view is built and re-attached to the same
      message — reusing a stopped view would leave buttons dead.
    - Game over: drop the components and show the result line instead, so the
      finished board stops offering moves. The message stays remembered so a
      later refresh (new game started from the Activity) can revive it.
    Returns True when the Discord message was actually updated (best effort).
    """
    existing = _channel_views.get(channel_id)
    message = getattr(existing, "message", None)
    file = _board_file(channel_id)
    over = chess_manager.is_game_over(channel_id)

    if over:
        if existing is not None:
            existing.stop()
            _channel_views.pop(channel_id, None)
        if message is None:
            message = _board_message_cache.get(channel_id)
        if message is None:
            return False
        _board_message_cache[channel_id] = message
        result = chess_manager.get_game_result_text(channel_id)
        lines = [line for line in (content, result) if line]
        try:
            await message.edit(content="\n".join(lines) or "Game over.", attachments=[file], view=ReviewStartView())
            return True
        except Exception as e:
            console.log(f"[ChessBoard] Web-driven final board refresh failed in {channel_id}: {e}", "WARN")
            _board_message_cache.pop(channel_id, None)
            return False

    # Game running: the previous view may be None (no board message yet) or a
    # stopped one (game ended, then a new game was started from the Activity).
    if message is None:
        message = _board_message_cache.get(channel_id)
    if message is None:
        return False
    if existing is None or existing.is_finished():
        mode = "pvp" if chess_manager.is_pvp_game(channel_id) else "engine"
        existing = ChessBoardView(channel_id, mode=mode)
        existing.current_targets = []
        existing._build_from_stage()
        try:
            await message.edit(content=content, attachments=[file], view=existing)
        except Exception as e:
            console.log(f"[ChessBoard] Web-driven board refresh failed in {channel_id}: {e}", "WARN")
            return False
        existing.message = message
        remember_board_message(channel_id, message.id)
        return True
    existing.current_targets = []
    existing._build_from_stage()
    try:
        await message.edit(content=content, attachments=[file], view=existing)
        return True
    except Exception as e:
        console.log(f"[ChessBoard] Web-driven board refresh failed in {channel_id}: {e}", "WARN")
        return False


class ChessPromoSelect(discord.ui.Select):
    def __init__(self, parent_view: "ChessBoardView", from_sq: str, to_sq: str):
        self.parent_view = parent_view
        self.from_sq = from_sq
        self.to_sq = to_sq
        options = [
            discord.SelectOption(label=name, value=code, emoji=emoji)
            for code, (name, emoji) in PROMO_LABELS.items()
        ]
        super().__init__(placeholder=f"Promote {from_sq}->{to_sq} to...", options=options, row=1)

    async def callback(self, interaction: discord.Interaction):
        if not await self.parent_view._check_owner(interaction):
            return
        await self.parent_view.handle_move(interaction, self.from_sq, self.to_sq, promotion=self.values[0])


class ChessToSelect(discord.ui.Select):
    def __init__(self, parent_view: "ChessBoardView", from_sq: str, targets: list):
        self.parent_view = parent_view
        self.from_sq = from_sq
        options = [
            discord.SelectOption(
                label=f"{from_sq} -> {to_sq}" + (" (promotes)" if is_promo else ""),
                value=to_sq,
            )
            for to_sq, is_promo in targets[:25]
        ]
        super().__init__(placeholder=f"Move {from_sq} to...", options=options, row=1)

    async def callback(self, interaction: discord.Interaction):
        if not await self.parent_view._check_owner(interaction):
            return
        to_sq = self.values[0]
        is_promo = dict(self.parent_view.current_targets).get(to_sq, False)
        if is_promo:
            await self.parent_view.ask_promotion(interaction, self.from_sq, to_sq)
        else:
            await self.parent_view.handle_move(interaction, self.from_sq, to_sq)


class ChessFromSelect(discord.ui.Select):
    def __init__(self, parent_view: "ChessBoardView", squares: list):
        self.parent_view = parent_view
        board = chess_manager._get_game(parent_view.channel_id)
        options = []
        for sq in squares[:25]:
            piece = board.piece_at(chess.parse_square(sq))
            symbol = PIECE_SYMBOLS.get(piece.symbol(), "") if piece else ""
            options.append(discord.SelectOption(label=f"{symbol} {sq}".strip(), value=sq))
        super().__init__(placeholder="Select a piece to move...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        if not await self.parent_view._check_owner(interaction):
            return
        await self.parent_view.show_targets(interaction, self.values[0])


def create_chess_session(interaction_channel_id: int, guild_id: int | None, user_id: int,
                         voice_id: int | None = None) -> int | None:
    """
    Register (or refresh) a chess-kind Activity session for the board button,
    mirroring how the DAW panel does it: primary key is the voice channel (when
    launching from voice) with the text channel kept in sync for API lookups.
    Returns the primary channel id used for the registry.
    """
    from arona.activity.sessions import registry
    launch_id = interaction_channel_id
    primary = voice_id or launch_id
    registry.create(primary, guild_id, user_id, text_channel_id=launch_id, kind="chess")
    return primary


class ChessActivityButton(discord.ui.Button):
    """Opens this chess game on the interactive board inside the Arona Discord
    Activity. Any user may click it — spectators land on the board in view mode,
    the two PvP players (or engine humans) can also play from there."""

    def __init__(self, parent_view: "ChessBoardView"):
        super().__init__(label="Interactive board", style=discord.ButtonStyle.primary, row=4)
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction):
        from arona.activity.sessions import registry
        launch_id = interaction.channel_id
        if launch_id is None:
            await interaction.response.send_message("Couldn't tell which channel this board is in.", ephemeral=True)
            return
        voice_id = None
        member_voice = getattr(interaction.user, "voice", None)
        if member_voice and member_voice.channel:
            voice_id = member_voice.channel.id
        primary = create_chess_session(launch_id, interaction.guild_id, interaction.user.id, voice_id=voice_id)
        try:
            await interaction.response.launch_activity()
        except discord.NotFound:
            console.log("Interactive board: interaction expired before launch (10062)", "WARN")
            registry.end(primary)
        except Exception as e:
            console.log(f"Interactive board launch failed: {e}", "ERROR")
            registry.end(primary)
            try:
                await interaction.response.send_message(f"Couldn't open the interactive board: `{e}`", ephemeral=True)
            except discord.HTTPException:
                pass


class ChessResignButton(discord.ui.Button):
    def __init__(self, parent_view: "ChessBoardView"):
        super().__init__(label="Resign", style=discord.ButtonStyle.danger, row=4)
        self.parent_view = parent_view
    async def callback(self, interaction: discord.Interaction):
        if not await self.parent_view._check_owner(interaction, require_turn=False):
            return
        channel_id = self.parent_view.channel_id
        resigning_side = None
        if self.parent_view.mode == "pvp":
            white_id, black_id = chess_manager.get_pvp_players(channel_id)
            resigning_side = "white" if interaction.user.id == white_id else "black"
        success, msg = chess_manager.resign_game(channel_id, resigning_side=resigning_side)
        board = chess_manager._get_game(channel_id)
        self.parent_view.current_targets = []
        if success:
            self.parent_view.stop()
        self.parent_view._build_from_stage()
        file = _board_file(channel_id)
        await interaction.response.edit_message(content=msg, attachments=[file], view=self.parent_view)


class ChessNewGameButton(discord.ui.Button):
    def __init__(self, parent_view: "ChessBoardView"):
        super().__init__(label="New game", style=discord.ButtonStyle.success, row=4)
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction):
        if not await self.parent_view._check_owner(interaction, require_turn=False):
            return
        channel_id = self.parent_view.channel_id
        reply_lines = []
        if self.parent_view.mode == "pvp":
            white_id, black_id = chess_manager.get_pvp_players(channel_id)
            success, msg = chess_manager.start_pvp_game(channel_id, white_id, black_id, time_control=chess_manager.get_time_control(channel_id))
            reply_lines.append(msg)
        else:
            user_color = chess_manager.get_user_color(channel_id)
            await chess_warmup()
            success, msg = chess_manager.start_engine_game(channel_id, user_color=user_color, time_control=chess_manager.get_time_control(channel_id), player_id=interaction.user.id)
            reply_lines.append(msg)
            if success and user_color == "black":
                # Arona is White, so Arona opens before the board shows.
                eng_success, eng_msg, _ = await chess_manager.engine_play_move(channel_id)
                reply_lines.append(eng_msg if eng_success else f"Engine move failed: {eng_msg}")
        board = chess_manager._get_game(channel_id)
        self.parent_view.current_targets = []
        self.parent_view._build_from_stage()
        if chess_manager.is_game_over(channel_id):
            self.parent_view.stop()
        file = _board_file(channel_id)
        await interaction.response.edit_message(content="\n".join(reply_lines), attachments=[file], view=self.parent_view)


class ChessRefreshButton(discord.ui.Button):
    def __init__(self, parent_view: "ChessBoardView"):
        super().__init__(label="Reset selection", style=discord.ButtonStyle.secondary, row=4)
        self.parent_view = parent_view

    async def callback(self, interaction: discord.Interaction):
        if not await self.parent_view._check_owner(interaction):
            return
        channel_id = self.parent_view.channel_id
        self.parent_view.current_targets = []
        if chess_manager.needs_engine_move(channel_id):
            # Arona's turn got lost (engine error / restart): this button makes her move.
            await interaction.response.defer()
            success, msg, _ = await chess_manager.engine_play_move(channel_id)
            self.parent_view._build_from_stage()
            await interaction.edit_original_response(
                content=msg if success else f"Engine move failed: {msg}",
                attachments=[_board_file(channel_id)], view=self.parent_view)
            return
        self.parent_view._build_from_stage()
        await interaction.response.edit_message(attachments=[_board_file(channel_id)], view=self.parent_view)


# One live interactive board per channel. Keeping the newest view over a
# channel means the latest board message stays usable indefinitely (no timeout)
# while older board messages from the same channel get their views stopped.
_channel_views: dict = {}


class ChessBoardView(discord.ui.View):
    """
    Attach to the board image message this manages. Clicking a piece then a
    destination plays the move and (if engine_mode) the local engine's reply,
    all via message edits — never a new message per move.

    timeout=None: the newest board message keeps working for as long as the
    bot is up (discord only expires a component interaction if the message
    itself is later edited without a view or the bot stops).
    """
    def __init__(self, channel_id: int, *, mode: str = "engine", owner_id: int = None, timeout: float = None):
        super().__init__(timeout=timeout)
        self.channel_id = channel_id
        # "engine" (vs local Stockfish) or "pvp" (vs another Discord user).
        self.mode = mode
        # None = anyone in the channel can play (matches the text-command behavior,
        # which has no author restriction either); set to lock it to whoever started it.
        # Ignored in pvp mode, where the two pvp_sessions player IDs gate moves instead.
        self.owner_id = owner_id
        self.current_targets: list = []
        self.message: discord.Message = None
        previous = _channel_views.get(channel_id)
        if previous is not None and previous is not self:
            previous.stop()
        _channel_views[channel_id] = self
        self._build_from_stage()

    async def _check_owner(self, interaction: discord.Interaction, require_turn: bool = True) -> bool:
        """
        Permission gate for every button/select callback.
        pvp mode: interaction.user must be one of the two pvp_sessions players; when
        require_turn is True (move selects) it must also be that player's turn on the
        board right now. require_turn=False (resign/new game) only checks membership.
        engine/legacy mode: unchanged owner_id check.
        """
        if self.mode == "pvp":
            white_id, black_id = chess_manager.get_pvp_players(self.channel_id)
            if interaction.user.id not in (white_id, black_id):
                await interaction.response.send_message("You are not a player in this game.", ephemeral=True)
                return False
            if require_turn:
                board = chess_manager._get_game(self.channel_id)
                expected_id = white_id if board.turn == chess.WHITE else black_id
                if interaction.user.id != expected_id:
                    await interaction.response.send_message("It's not your turn yet.", ephemeral=True)
                    return False
            return True
        if self.owner_id is not None and interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your game to move in.", ephemeral=True)
            return False
        return True

    def _build_from_stage(self):
        self.clear_items()
        if not chess_manager.is_game_over(self.channel_id) and not chess_manager.is_arona_turn(self.channel_id):
            squares = chess_manager.get_movable_squares(self.channel_id)
            if squares:
                self.add_item(ChessFromSelect(self, squares))
        if chess_manager.is_game_over(self.channel_id):
            # this view gets stopped on game over, so only the persistent buttons can still work
            self.add_item(ReviewButton(row=4))
            self.add_item(ExportPgnButton(row=4))
        self.add_item(ChessRefreshButton(self))
        self.add_item(ChessResignButton(self))
        self.add_item(ChessNewGameButton(self))
        self.add_item(ChessActivityButton(self))

    async def show_targets(self, interaction: discord.Interaction, from_sq: str):
        targets = chess_manager.get_legal_targets(self.channel_id, from_sq)
        self.current_targets = targets
        self.clear_items()
        squares = chess_manager.get_movable_squares(self.channel_id)
        if squares:
            self.add_item(ChessFromSelect(self, squares))
        if targets:
            self.add_item(ChessToSelect(self, from_sq, targets))
        self.add_item(ChessRefreshButton(self))
        self.add_item(ChessNewGameButton(self))
        self.add_item(ChessActivityButton(self))
        file = _board_file(self.channel_id, highlight_from=from_sq, highlight_targets=[t for t, _ in targets])
        await interaction.response.edit_message(attachments=[file], view=self)

    async def ask_promotion(self, interaction: discord.Interaction, from_sq: str, to_sq: str):
        self.clear_items()
        self.add_item(ChessPromoSelect(self, from_sq, to_sq))
        self.add_item(ChessRefreshButton(self))
        self.add_item(ChessNewGameButton(self))
        self.add_item(ChessActivityButton(self))
        file = _board_file(self.channel_id, highlight_from=from_sq, highlight_targets=[to_sq])
        await interaction.response.edit_message(attachments=[file], view=self)

    async def handle_move(self, interaction: discord.Interaction, from_sq: str, to_sq: str, promotion: str = None):
        move_str = f"{from_sq}{to_sq}{promotion or ''}"
        success, msg, _ = chess_manager.play_user_move(self.channel_id, move_str)
        lines = [msg] if success else [f"Move failed: {msg}"]

        board = chess_manager._get_game(self.channel_id)
        self.current_targets = []
        self._build_from_stage()
        if chess_manager.is_game_over(self.channel_id):
            self.stop()
        if success and self.mode == "engine" and not chess_manager.is_game_over(self.channel_id):
            # Update the board with the player's move instantly, engine reply
            # lands right after in a follow-up edit so the UI never stalls.
            lines.append("Arona is thinking...")
            file = _board_file(self.channel_id)
            await interaction.response.edit_message(content="\n".join(lines), attachments=[file], view=self)
            eng_success, eng_msg, _ = await chess_manager.engine_play_move(self.channel_id)
            lines.pop()
            lines.append(eng_msg if eng_success else f"Engine move failed: {eng_msg}")
            if chess_manager.is_game_over(self.channel_id):
                self.stop()
            self._build_from_stage()
            file = _board_file(self.channel_id)
            await interaction.edit_original_response(content="\n".join(lines), attachments=[file], view=self)
        else:
            if success and self.mode == "pvp" and not chess_manager.is_game_over(self.channel_id):
                next_id = chess_manager.get_pvp_turn_user_id(self.channel_id)
                lines.append(f"It's <@{next_id}>'s turn.")
            file = _board_file(self.channel_id)
            await interaction.response.edit_message(content="\n".join(lines), attachments=[file], view=self)

    async def on_timeout(self):
        if self.message is None:
            return
        for item in self.children:
            item.disabled = True
        try:
            await self.message.edit(view=self)
        except Exception as e:
            console.log(f"[ChessBoardView] Failed to disable on timeout: {e}", "WARN")


class ChessChallengeView(discord.ui.View):
    """
    Accept/Decline buttons for a PvP challenge (!arona chess challenge @user [white|black]).
    Only the challenged user can respond; on accept it starts a PvP game and
    sends a fresh interactive board. `challenger_color` picks which side the
    challenger takes ("white" default, "black" otherwise); the challenged user
    gets the other side.
    """
    def __init__(self, channel_id: int, challenger_id: int, challenged_id: int,
                 challenger_color: str = "white", timeout: float = 120, time_control=None):
        super().__init__(timeout=timeout)
        self.channel_id = channel_id
        self.challenger_id = challenger_id
        self.challenged_id = challenged_id
        self.challenger_color = "black" if str(challenger_color).lower().startswith("b") else "white"
        if self.challenger_color == "white":
            self.white_id, self.black_id = challenger_id, challenged_id
        else:
            self.white_id, self.black_id = challenged_id, challenger_id
        self.message: discord.Message = None
        self.responded = False
        self.time_control = time_control        # (base_minutes, increment_seconds) or None

    def _tc_text(self) -> str:
        if not self.time_control:
            return ""
        return (
            f"⏱️ **{chess_manager.format_time_control(self.time_control)}** "
            f"({chess_manager.time_control_category(self.time_control)}). "
        )

    def challenge_text(self) -> str:
        """Announcement line naming who plays White and who plays Black."""
        return (
            f"<@{self.challenged_id}>, <@{self.challenger_id}> challenged you to a chess game! "
            f"<@{self.challenger_id}> plays as **White**, <@{self.challenged_id}> plays as **Black**. "
            f"{self._tc_text()}Click to respond."
        )

    async def _check_challenged(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.challenged_id:
            await interaction.response.send_message("This challenge isn't for you.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_challenged(interaction):
            return
        self.responded = True
        self.stop()
        success, msg = chess_manager.start_pvp_game(self.channel_id, self.white_id, self.black_id, time_control=self.time_control)
        await interaction.response.edit_message(content=msg, view=None)
        board_view = ChessBoardView(self.channel_id, mode="pvp")
        file = _board_file(self.channel_id)
        board_view.message = await interaction.channel.send(file=file, view=board_view)
        remember_board_message(self.channel_id, board_view.message.id)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_challenged(interaction):
            return
        self.responded = True
        self.stop()
        await interaction.response.edit_message(
            content=f"<@{self.challenged_id}> declined the challenge.", view=None
        )

    async def on_timeout(self):
        if self.responded or self.message is None:
            return
        try:
            await self.message.edit(content="The challenge has expired (no response).", view=None)
        except Exception as e:
            console.log(f"[ChessChallengeView] Failed to edit on timeout: {e}", "WARN")
