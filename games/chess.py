import chess
import chess.engine
import asyncio
import shutil
import base64
import io
import os
import json
import re
import time
from PIL import Image, ImageDraw, ImageFont
from typing import Union, Tuple, Optional
from console import console
from games import chess_full
from games.chess_style import choose_move
from config import (
    CHESS_ENGINE_PATH,
    CHESS_ENGINE_DEFAULT_ELO,
    CHESS_ENGINE_MIN_ELO,
    CHESS_ENGINE_MAX_ELO,
    CHESS_FULL_POWER_TIME,
    CHESS_MITTENS_TIME,
    CHESS_FULL_POWER_SHOWN_ELO,
    CHESS_FULL_POWER_THREADS,
    CHESS_FULL_POWER_HASH_MB,
    CHESS_ENGINE_MOVE_TIME,
    CHESS_ENGINE_THINK_TIME,
)

FULL_POWER_ABOVE = 3190  # Stockfish's highest UCI_Elo
MITTENS_ELO = 1  # easter egg: listed as 1 elo, actually plays at full power


def shown_elo(elo):
    """The number to display: every full-power setting is shown as the estimated real strength."""
    return CHESS_FULL_POWER_SHOWN_ELO if elo and elo > FULL_POWER_ABOVE else elo

def board_over(board) -> bool:
    """Game finished on the board. Threefold and fifty-move draws apply automatically (like chess.com)."""
    return board.is_game_over() or board.is_fifty_moves() or board.is_repetition(3)


def draw_or_mate(board) -> str:
    """'checkmate', the kind of draw, or '' while the game goes on."""
    if board.is_checkmate():
        return "checkmate"
    if board.is_stalemate():
        return "stalemate"
    if board.is_insufficient_material():
        return "insufficient material"
    if board.is_fifty_moves() or board.is_seventyfive_moves():
        return "fifty-move rule"
    if board.is_repetition(3):
        return "threefold repetition"
    return ""


class DiscordChessManager:
    def __init__(self):
        self.COLOR_LIGHT = "#EBECD0"
        self.COLOR_DARK = "#779556"
        self.COLOR_HIGHLIGHT = (247, 247, 105, 180)
        # Interactive-board selection colors (from-square fill / legal-target dot-ring)
        self.COLOR_SELECT = (247, 247, 105, 180)
        self.COLOR_TARGET = (20, 20, 20, 140)
        
        # Map chess pieces to texture file names
        self.pieces_map = {
            'R': 'white-rook', 'N': 'white-knight', 'B': 'white-bishop', 
            'Q': 'white-queen', 'K': 'white-king', 'P': 'white-pawn',
            'r': 'black-rook', 'n': 'black-knight', 'b': 'black-bishop', 
            'q': 'black-queen', 'k': 'black-king', 'p': 'black-pawn'
        }
        
        # Get assets path
        self.assets_path = os.path.join(os.path.dirname(__file__), "assets", "chess-pieces")
        self.piece_images = {}
        self._load_piece_images()

        # Performance caches: resized piece sprites + pre-rendered board squares.
        self._piece_cache = {}
        self._board_base_cache = {}
        self._coord_font = None

        # Board geometry: pure 8x8 grid; tiny coordinate labels drawn inside the
# square corners (rank numbers down the left edge, file letters along the
# bottom edge) so no extra strips/margins are needed.
        self.SQ = 50
        self.GRID = self.SQ * 8          # 400
        self.OFF_X = 0
        self.OFF_Y = 0
        self.OFF_R = 0
        self.OFF_B = 0
        self.TOTAL_W = self.GRID
        self.TOTAL_H = self.GRID
        
        # Games storage - in-memory cache
        self.games = {}
        # Channels where the human player resigned (game is over; engine/human
        # wins by forfeit). True = engine wins, since the human always resigns.
        self.resigned = {}
        
        # File path for persistent storage
        self.games_file = os.path.join(os.path.dirname(__file__), "chess_games.json")
        
        # Load games from file on startup
        self.load_games()

        # ── Local chess engine (no Gemini calls) ──────────────
        # Per-channel engine sessions: {channel_id: {"elo": int}}
        # Presence of a channel_id in this dict means "!arona chess" engine
        # mode is active there — moves get answered by the local engine
        # instead of going through Gemini function calling.
        self.engine_path = self._resolve_engine_path()
        self.engine_sessions = {}
        self.engine_sessions_file = os.path.join(os.path.dirname(__file__), "chess_engine_sessions.json")
        # Serializes engine access per channel so two moves in the same
        # channel can't spawn overlapping engine processes.
        self._engine_locks = {}
        # When the user's last move was applied (per channel). CHESS_ENGINE_MOVE_TIME
        # is counted from this moment as a short pause so the user gets to see
        # their own move on the board before Arona begins searching.
        self._last_user_move_time = {}
        self.load_engine_sessions()

        # PvP (human vs human) sessions: per-channel {white, black} user id pairing.
        # Presence of a channel_id here means that board is a PvP game -- mutually
        # exclusive with engine_sessions for the same channel (starting one clears the other).
        self.pvp_sessions = {}
        self.pvp_sessions_file = os.path.join(os.path.dirname(__file__), "chess_pvp_sessions.json")
        self.load_pvp_sessions()

        # Game clocks, only present for timed games:
        # {channel_id: {"white": secs, "black": secs, "inc": secs, "last": epoch, "flagged": None|"white"|"black"}}
        self.clocks = {}
        self.clocks_file = os.path.join(os.path.dirname(__file__), "chess_clocks.json")
        self.load_clocks()

    def _load_piece_images(self):
        """Load all piece images into memory."""
        for piece_symbol, piece_name in self.pieces_map.items():
            try:
                img_path = os.path.join(self.assets_path, f"{piece_name}.png")
                if os.path.exists(img_path):
                    self.piece_images[piece_symbol] = Image.open(img_path).convert("RGBA")
            except Exception as e:
                console.log(f"Error loading {piece_name}: {e}", "ERROR")

    def load_games(self):
        """Load all games from JSON file into memory."""
        self.history_file = os.path.join(os.path.dirname(self.games_file), "chess_history.json")
        self.history = {}       # {"channel_id": {"current": snapshot | None, "last": last finished game}}
        self._snapped = {}      # channel_id -> (Board, signature) already recorded in history
        try:
            if os.path.exists(self.history_file):
                with open(self.history_file, 'r', encoding='utf-8') as f:
                    self.history = json.load(f)
        except Exception as e:
            console.log(f"Error loading chess history: {e}", "ERROR")
        # Resignations live next to the positions: a FEN alone can't tell a resigned game is over.
        self.resigned_file = os.path.join(os.path.dirname(self.games_file), "chess_resigned.json")
        try:
            if os.path.exists(self.resigned_file):
                with open(self.resigned_file, 'r', encoding='utf-8') as f:
                    self.resigned = {int(k): v for k, v in json.load(f).items()}
        except Exception as e:
            console.log(f"Error loading chess resignations: {e}", "ERROR")
        try:
            if os.path.exists(self.games_file):
                with open(self.games_file, 'r') as f:
                    data = json.load(f)
                    for channel_id_str, fen in data.items():
                        try:
                            channel_id = int(channel_id_str)
                            board = self._restore_moves(channel_id, chess.Board(fen))
                            self.games[channel_id] = board
                            self._snapped[channel_id] = (board, self._history_signature(channel_id, board, loading=True))
                        except Exception as e:
                            console.log(f"Error loading game for channel {channel_id_str}: {e}", "ERROR")
                console.log(f"Loaded {len(self.games)} chess games from file", "INFO")
        except Exception as e:
            print(f"Error loading games from file: {e}")

    def _restore_moves(self, channel_id, board):
        """Replay the recorded moves onto a freshly loaded position, if they still lead to it."""
        snap = (self.history.get(str(channel_id)) or {}).get("current")
        if not snap:
            return board
        try:
            replay = chess.Board(snap["start_fen"])
            for uci in snap["moves"]:
                replay.push_uci(uci)
            return replay if replay.fen() == board.fen() else board
        except (ValueError, KeyError):
            return board

    def _history_signature(self, channel_id, board, loading: bool = False):
        clock = {} if loading else (self.clocks.get(channel_id) or {})
        return (len(board.move_stack), board.peek().uci() if board.move_stack else None,
                self.resigned.get(channel_id) or None, clock.get("flagged"))

    def _pgn_result(self, channel_id) -> str:
        result = self.get_game_result_text(channel_id)
        if not result:
            return "*"
        low = result.lower()
        if ("draw" in low or "insufficient" in low or "stalemate" in low
                or "repetition" in low or "fifty" in low or "50-move" in low):
            return "1/2-1/2"
        winner = self.get_winner_color(channel_id)
        if winner == "white":
            return "1-0"
        if winner == "black":
            return "0-1"
        return "1/2-1/2"

    def _pgn_termination(self, channel_id) -> str:
        result = self.get_game_result_text(channel_id)
        if not result:
            return "unterminated"
        low = result.lower()
        if "resign" in low:
            return "resignation"
        if "checkmate" in low:
            return "checkmate"
        if "insufficient" in low:
            return "timeout vs insufficient material" if "timeout" in low else "insufficient material"
        if "on time" in low or "timeout" in low or "forfeit" in low:
            return "time forfeit"
        if "stalemate" in low:
            return "stalemate"
        if "repetition" in low:
            return "threefold repetition"
        if "fifty" in low or "50-move" in low:
            return "fifty-move rule"
        if "draw" in low:
            return "draw"
        return "normal"

    def _pgn_time_control(self, channel_id):
        tc = self.get_time_control(channel_id)
        if not tc:
            return None
        return f"{int(round(float(tc[0]) * 60))}+{int(tc[1])}"

    def _snapshot(self, channel_id, board) -> dict:
        pvp = self.is_pvp_game(channel_id)
        engine = self.is_engine_game(channel_id)
        white, black = self.get_pvp_players(channel_id) if pvp else (None, None)
        result = self.get_game_result_text(channel_id)
        return {
            "start_fen": board.root().fen(),
            "moves": [m.uci() for m in board.move_stack],
            "pgn": board.root().variation_san(board.move_stack) if board.move_stack else "",
            "final_fen": board.fen(),
            "result": result,
            "pgn_result": self._pgn_result(channel_id),
            "termination": self._pgn_termination(channel_id),
            "time_control": self._pgn_time_control(channel_id),
            "mode": "pvp" if pvp else ("engine" if engine else "chat"),
            "user_color": self.get_user_color(channel_id) if engine else "white",
            "elo": self.get_engine_elo(channel_id) if engine else None,
            "player_id": self.get_engine_player(channel_id) if engine else None,
            "white": white, "black": black,
            "ended_at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()) if result else None,
        }

    def _record_history(self):
        """Keep each channel's move list, and the last game that finished or was replaced."""
        changed = False
        for channel_id, board in list(self.games.items()):
            seen = self._snapped.get(channel_id)
            signature = self._history_signature(channel_id, board)
            if seen and seen[0] is board and seen[1] == signature:
                continue
            try:
                entry = self.history.setdefault(str(channel_id), {})
                old = entry.get("current")
                if seen and seen[0] is not board and old and old["moves"]:      # a new game replaced it
                    old["ended_at"] = old["ended_at"] or time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
                    entry["last"] = old
                snap = self._snapshot(channel_id, board) if board.move_stack else None
                entry["current"] = snap
                if snap and snap["result"]:
                    entry["last"] = dict(snap)
                self._snapped[channel_id] = (board, signature)
                changed = True
            except Exception as e:
                console.log(f"Error recording chess history for {channel_id}: {e}", "ERROR")
        if changed:
            try:
                with open(self.history_file + ".tmp", 'w', encoding='utf-8') as f:
                    json.dump(self.history, f)
                os.replace(self.history_file + ".tmp", self.history_file)
            except Exception as e:
                console.log(f"Error saving chess history: {e}", "ERROR")

    def save_games(self):
        """Save all current games to JSON file."""
        self._record_history()
        try:
            data = {str(channel_id): board.fen() for channel_id, board in self.games.items()}
            os.makedirs(os.path.dirname(self.games_file), exist_ok=True)
            with open(self.games_file, 'w') as f:
                json.dump(data, f, indent=2)
            with open(self.resigned_file + ".tmp", 'w', encoding='utf-8') as f:
                json.dump({str(k): v for k, v in self.resigned.items() if v}, f)
            os.replace(self.resigned_file + ".tmp", self.resigned_file)
        except Exception as e:
            print(f"Error saving games to file: {e}")

    # ── Local engine: session persistence ──────────────────────

    def _resolve_engine_path(self):
        """
        Find a UCI-compatible chess engine binary. Any engine works
        (Stockfish, Lc0, etc) as long as it speaks the UCI protocol.
        Lookup order:
          1. config.CHESS_ENGINE_PATH / env var CHESS_ENGINE_PATH or STOCKFISH_PATH
          2. games/assets/engine/ (bundled binary, if you drop one there)
          3. system PATH
        """
        candidates = []
        env_path = os.environ.get("CHESS_ENGINE_PATH") or os.environ.get("STOCKFISH_PATH")
        if CHESS_ENGINE_PATH:
            candidates.append(CHESS_ENGINE_PATH)
        if env_path:
            candidates.append(env_path)
        for c in candidates:
            if c and os.path.isfile(c):
                return c

        bundled_dir = os.path.join(os.path.dirname(__file__), "assets", "engine")
        if os.path.isdir(bundled_dir):
            for fname in os.listdir(bundled_dir):
                lower = fname.lower()
                if lower.endswith(".exe") or "stockfish" in lower or "engine" in lower:
                    full = os.path.join(bundled_dir, fname)
                    if os.path.isfile(full) and os.access(full, os.X_OK) or lower.endswith(".exe"):
                        return full

        for name in ("stockfish", "stockfish.exe", "stockfish-windows-x86-64-avx2.exe",
                     "stockfish-windows-x86-64.exe", "lc0", "lc0.exe"):
            found = shutil.which(name)
            if found:
                return found

        return None

    def has_engine(self) -> bool:
        return bool(self.engine_path)

    def get_move_history(self, channel_id) -> list:
        """SAN move list for the channel's game, e.g. ['e4','e5','Nf3'] for the side panel."""
        board = self._get_game(channel_id)
        if not board.move_stack:
            return []
        # variation_san validates from the position its first move is played in, so
        # replay from the root board rather than the (possibly mid-game) current one.
        # Its output mixes in "1."/"1..." move-number tokens — strip those out.
        raw = board.root().variation_san(board.move_stack).split()
        return [token for token in raw if not re.match(r"^\d+\.+\s*$", token)]

    def get_game_result_text(self, channel_id):
        """
        Human-readable game-over line for the board message, e.g.
        'White wins by checkmate!'. Empty string while the game is still running
        (or no engine/PvP session — legacy channels just show nothing).
        """
        board = self._get_game(channel_id)
        if not self.is_engine_game(channel_id) and not self.is_pvp_game(channel_id):
            return ""
        resigning_side = self.resigned.get(channel_id)
        if resigning_side is True:
            return "You resigned — Arona wins."
        if resigning_side in ("white", "black"):
            winner = "White" if resigning_side == "black" else "Black"
            return f"{winner} wins by resignation!"
        flagged = self._flagged_side(channel_id)
        if flagged:
            winner_color = chess.BLACK if flagged == "white" else chess.WHITE
            if board.has_insufficient_material(winner_color):
                return "Draw — timeout vs insufficient material."
            return f"{'Black' if flagged == 'white' else 'White'} wins on time!"
        outcome = draw_or_mate(board)
        if outcome == "checkmate":
            winner = "White" if board.turn == chess.BLACK else "Black"
            return f"{winner} wins by checkmate!"
        return f"Draw — {outcome}." if outcome else ""

    def load_engine_sessions(self):
        """Load per-channel engine session (elo) state from disk."""
        try:
            if os.path.exists(self.engine_sessions_file):
                with open(self.engine_sessions_file, 'r') as f:
                    data = json.load(f)
                self.engine_sessions = {int(k): v for k, v in data.items()}
                console.log(f"Loaded {len(self.engine_sessions)} chess engine sessions from file", "INFO")
        except Exception as e:
            console.log(f"Error loading chess engine sessions: {e}", "ERROR")

    def save_engine_sessions(self):
        try:
            data = {str(k): v for k, v in self.engine_sessions.items()}
            os.makedirs(os.path.dirname(self.engine_sessions_file), exist_ok=True)
            with open(self.engine_sessions_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            console.log(f"Error saving chess engine sessions: {e}", "ERROR")

    def is_engine_game(self, channel_id) -> bool:
        return channel_id in self.engine_sessions

    def get_engine_elo(self, channel_id) -> Optional[int]:
        session = self.engine_sessions.get(channel_id)
        return session.get("elo") if session else None

    def set_engine_elo(self, channel_id, elo) -> Optional[int]:
        """Change engine strength of the running game; takes effect on the engine's next move."""
        session = self.engine_sessions.get(channel_id)
        if session is None:
            return None
        session["elo"] = self._clamp_elo(elo)
        self.save_engine_sessions()
        return session["elo"]

    def get_engine_player(self, channel_id) -> Optional[int]:
        """Discord user id locked to the human seat in this channel's engine game, if known."""
        session = self.engine_sessions.get(channel_id)
        pid = session.get("player_id") if session else None
        try:
            return int(pid) if pid is not None else None
        except (TypeError, ValueError):
            return None

    def set_engine_player(self, channel_id, user_id) -> Optional[int]:
        """Lock the engine game's human seat to user_id (None clears the lock)."""
        session = self.engine_sessions.get(channel_id)
        if session is None:
            return None
        if user_id is None:
            session.pop("player_id", None)
        else:
            session["player_id"] = int(user_id)
        self.save_engine_sessions()
        return session.get("player_id")

    def get_user_color(self, channel_id) -> str:
        """Side the human plays in this channel's engine game ('white' or 'black')."""
        session = self.engine_sessions.get(channel_id)
        if session and session.get("user_color") == "black":
            return "black"
        return "white"

    def get_board_perspective(self, channel_id) -> bool:
        """
        True when the board should be drawn from Black's point of view
        (Black pieces at the bottom).
        - PvP: flip to the side to move, so each player sees their own pieces down.
        - Engine game: flip to the human's color.
        """
        if self.is_pvp_game(channel_id):
            return self._get_game(channel_id).turn == chess.BLACK
        if self.is_engine_game(channel_id):
            return self.get_user_color(channel_id) == "black"
        return False

    def load_pvp_sessions(self):
        try:
            if os.path.exists(self.pvp_sessions_file):
                with open(self.pvp_sessions_file, 'r') as f:
                    data = json.load(f)
                self.pvp_sessions = {int(k): v for k, v in data.items()}
                console.log(f"Loaded {len(self.pvp_sessions)} chess PvP sessions from file", "INFO")
        except Exception as e:
            console.log(f"Error loading chess PvP sessions: {e}", "ERROR")

    def save_pvp_sessions(self):
        try:
            data = {str(k): v for k, v in self.pvp_sessions.items()}
            os.makedirs(os.path.dirname(self.pvp_sessions_file), exist_ok=True)
            with open(self.pvp_sessions_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            console.log(f"Error saving chess PvP sessions: {e}", "ERROR")

    def is_pvp_game(self, channel_id) -> bool:
        return channel_id in self.pvp_sessions

    def get_pvp_players(self, channel_id):
        """(white_user_id, black_user_id) for this channel's PvP game, or (None, None)."""
        session = self.pvp_sessions.get(channel_id, {})
        return session.get("white"), session.get("black")

    def is_pvp_participant(self, channel_id, user_id) -> bool:
        white_id, black_id = self.get_pvp_players(channel_id)
        return user_id in (white_id, black_id)

    def get_pvp_turn_user_id(self, channel_id):
        """Discord user id whose turn it is right now, for a PvP game (or None)."""
        if not self.is_pvp_game(channel_id):
            return None
        board = self._get_game(channel_id)
        white_id, black_id = self.get_pvp_players(channel_id)
        return white_id if board.turn == chess.WHITE else black_id

    def start_pvp_game(self, channel_id, white_id: int, black_id: int, time_control=None) -> Tuple[bool, str]:
        """Start a fresh PvP game between two Discord users. Clears engine mode for this channel."""
        if channel_id in self.engine_sessions:
            del self.engine_sessions[channel_id]
            self.save_engine_sessions()
        self.games[channel_id] = chess.Board()
        self.resigned[channel_id] = False
        session = {"white": white_id, "black": black_id}
        if time_control:
            session["tc"] = [time_control[0], time_control[1]]
        self.pvp_sessions[channel_id] = session
        self._init_clock(channel_id)
        self.save_games()
        self.save_pvp_sessions()
        return True, (
            f"PvP game started! <@{white_id}> plays as **White**, <@{black_id}> plays as **Black**.\n"
            f"Use the board below to make your move, or `!arona chess move <move>` when it's your turn."
            f"{self._time_control_note(channel_id)}"
        )

    def stop_pvp_game(self, channel_id) -> Tuple[bool, str]:
        """Turn off PvP mode for this channel. Board state is kept."""
        if channel_id not in self.pvp_sessions:
            return False, "No PvP game is running in this channel."
        del self.pvp_sessions[channel_id]
        self.save_pvp_sessions()
        self._clear_clock(channel_id)
        return True, "PvP game stopped. The board position is still saved."

    # ── Time control (game clock) ──────────────────────────────
    # A time control is (base_minutes, increment_seconds), e.g. (3.0, 2) = "3+2".
    # Both clocks only start ticking once each side has made its first move.
    @staticmethod
    def parse_time_control(text) -> Optional[Tuple[float, int]]:
        """'3+2' -> (3.0, 2); '10' -> (10.0, 0). None when invalid or out of range."""
        m = re.match(r"^(\d+(?:[.,]\d+)?)(?:\+(\d+))?$", str(text).strip())
        if not m:
            return None
        base = float(m.group(1).replace(",", "."))
        inc = int(m.group(2) or 0)
        if not (0.25 <= base <= 180) or inc > 60:
            return None
        return base, inc

    @staticmethod
    def format_time_control(tc) -> str:
        return f"{tc[0]:g}+{int(tc[1])}"

    @staticmethod
    def time_control_category(tc) -> str:
        """Lichess-style speed bucket from estimated game length (base + 40 moves of increment)."""
        est = tc[0] * 60 + tc[1] * 40
        if est < 30:
            return "UltraBullet"
        if est < 180:
            return "Bullet"
        if est < 480:
            return "Blitz"
        if est < 1500:
            return "Rapid"
        return "Classical"

    def get_winner_color(self, channel_id):
        """'white' | 'black' | None (draw / game still running). Mirrors get_game_result_text.

        The Activity board uses this to play win/defeat music for the local viewer.
        """
        if not self.is_engine_game(channel_id) and not self.is_pvp_game(channel_id):
            return None
        board = self._get_game(channel_id)
        resigning_side = self.resigned.get(channel_id)
        if resigning_side is True:
            # Engine game: the human resigned, Arona (the bot color) wins.
            return "black" if self.get_user_color(channel_id) == "white" else "white"
        if resigning_side in ("white", "black"):
            return "black" if resigning_side == "white" else "white"
        flagged = self._flagged_side(channel_id)
        if flagged:
            winner_color = chess.BLACK if flagged == "white" else chess.WHITE
            if board.has_insufficient_material(winner_color):
                return None                       # timeout vs insufficient material = draw
            return "white" if winner_color == chess.WHITE else "black"
        if board.is_checkmate():
            return "white" if board.turn == chess.BLACK else "black"
        return None                               # stalemate / insufficient material / fifty-move / repetition

    def get_time_control(self, channel_id):
        """(base_minutes, increment_seconds) for this channel's game, or None when untimed."""
        session = self.pvp_sessions.get(channel_id) or self.engine_sessions.get(channel_id) or {}
        tc = session.get("tc")
        return (float(tc[0]), int(tc[1])) if tc else None

    def _time_control_note(self, channel_id) -> str:
        tc = self.get_time_control(channel_id)
        if not tc:
            return ""
        return (
            f"\n⏱️ Time control: **{self.format_time_control(tc)}** ({self.time_control_category(tc)}). "
            f"Clocks start once both sides have made their first move."
        )

    def load_clocks(self):
        try:
            if os.path.exists(self.clocks_file):
                with open(self.clocks_file, 'r') as f:
                    data = json.load(f)
                for k, v in data.items():
                    channel_id = int(k)
                    if self.get_time_control(channel_id):
                        self.clocks[channel_id] = v
        except Exception as e:
            console.log(f"Error loading chess clocks: {e}", "ERROR")

    def save_clocks(self):
        try:
            data = {str(k): v for k, v in self.clocks.items()}
            os.makedirs(os.path.dirname(self.clocks_file), exist_ok=True)
            with open(self.clocks_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            console.log(f"Error saving chess clocks: {e}", "ERROR")

    def _init_clock(self, channel_id):
        """(Re)create the clock from the session's time control; drops it for untimed games."""
        tc = self.get_time_control(channel_id)
        if tc:
            secs = tc[0] * 60.0
            self.clocks[channel_id] = {"white": secs, "black": secs, "inc": tc[1], "last": time.time(), "flagged": None}
        else:
            self.clocks.pop(channel_id, None)
        self.save_clocks()

    def _clear_clock(self, channel_id):
        if self.clocks.pop(channel_id, None) is not None:
            self.save_clocks()

    def _flagged_side(self, channel_id) -> Optional[str]:
        clk = self.clocks.get(channel_id)
        return clk.get("flagged") if clk else None

    def _clock_running(self, channel_id) -> bool:
        clk = self.clocks.get(channel_id)
        if not clk or clk.get("flagged"):
            return False
        return len(self._get_game(channel_id).move_stack) >= 2

    def _clock_remaining(self, channel_id, color: str) -> Optional[float]:
        """Seconds left for `color` right now (live for the side to move), None when untimed."""
        clk = self.clocks.get(channel_id)
        if not clk:
            return None
        remaining = float(clk[color])
        board = self._get_game(channel_id)
        if self._clock_running(channel_id) and not board_over(board) and not self.resigned.get(channel_id):
            turn = "white" if board.turn == chess.WHITE else "black"
            if turn == color:
                remaining -= time.time() - clk["last"]
        return max(0.0, remaining)

    def _check_flag(self, channel_id):
        """Mark the side to move as flagged when its clock has run out."""
        clk = self.clocks.get(channel_id)
        if not clk or clk.get("flagged") or self.resigned.get(channel_id):
            return
        board = self._get_game(channel_id)
        if board_over(board) or not self._clock_running(channel_id):
            return
        turn = "white" if board.turn == chess.WHITE else "black"
        if self._clock_remaining(channel_id, turn) <= 0:
            clk[turn] = 0.0
            clk["flagged"] = turn
            self.save_clocks()
            self.save_games()       # a time-out ends the game without a move

    def _clock_on_move(self, channel_id, mover: str, plies_before: int):
        """Settle the mover's clock after a move was pushed: subtract think time, add increment."""
        clk = self.clocks.get(channel_id)
        if not clk or clk.get("flagged"):
            return
        now = time.time()
        if plies_before >= 2:
            clk[mover] = max(0.0, float(clk[mover]) - (now - clk["last"])) + clk["inc"]
        clk["last"] = now
        self.save_clocks()

    def get_clock_state(self, channel_id) -> Optional[dict]:
        """Snapshot for the Activity: remaining ms per side + whether the clock is ticking. None when untimed."""
        tc = self.get_time_control(channel_id)
        clk = self.clocks.get(channel_id)
        if not tc or not clk:
            return None
        over = self.is_game_over(channel_id)      # also settles a fallen flag
        board = self._get_game(channel_id)
        return {
            "label": self.format_time_control(tc),
            "category": self.time_control_category(tc),
            "increment": int(tc[1]),
            "white_ms": int(self._clock_remaining(channel_id, "white") * 1000),
            "black_ms": int(self._clock_remaining(channel_id, "black") * 1000),
            "running": bool(self._clock_running(channel_id) and not over),
            "started": len(board.move_stack) >= 2,
            "flagged": clk.get("flagged"),
        }

    def _clamp_elo(self, elo) -> int:
        try:
            elo = int(elo)
        except (TypeError, ValueError):
            return CHESS_ENGINE_DEFAULT_ELO
        if elo == MITTENS_ELO:
            return MITTENS_ELO
        return max(CHESS_ENGINE_MIN_ELO, min(CHESS_ENGINE_MAX_ELO, elo))

    def is_mittens(self, channel_id) -> bool:
        """Mittens mode: engine game listed at 1 elo (plays at full strength)."""
        return self.is_engine_game(channel_id) and self.get_engine_elo(channel_id) == MITTENS_ELO

    def start_engine_game(self, channel_id, elo=None, user_color: str = "white", time_control=None,
                          player_id=None) -> Tuple[bool, str]:
        """Start a fresh local-engine game in this channel. Player can be White or Black."""
        if not self.has_engine():
            return False, (
                "No local chess engine found on the server. Set `CHESS_ENGINE_PATH` "
                "(or `STOCKFISH_PATH`) in `.env`, or drop a UCI engine binary into "
                "`games/assets/engine/`."
            )
        if channel_id in self.pvp_sessions:
            del self.pvp_sessions[channel_id]
            self.save_pvp_sessions()
        user_color = "black" if str(user_color).lower().startswith("b") else "white"
        engine_color = "Black" if user_color == "white" else "White"
        final_elo = self._clamp_elo(elo) if elo is not None else CHESS_ENGINE_DEFAULT_ELO
        self.games[channel_id] = chess.Board()
        self.resigned[channel_id] = False
        session = {"elo": final_elo, "user_color": user_color}
        if player_id is not None:
            session["player_id"] = int(player_id)
        if time_control:
            session["tc"] = [time_control[0], time_control[1]]
        self.engine_sessions[channel_id] = session
        self._init_clock(channel_id)
        self.save_games()
        self.save_engine_sessions()
        elo_text = ("⚡ Arona 1 elo 🐱" if final_elo == MITTENS_ELO else f"~**{shown_elo(final_elo)} ELO**")
        return True, (
            f"Game started! You're **{'White' if user_color == 'white' else 'Black'}**, "
            f"Arona is **{engine_color}** — {elo_text}.\n"
            f"Use the dropdowns on the board below to move, or type `!arona chess move <move>` (UCI or SAN, e.g. `e2e4` or `Nf3`)."
            f"{self._time_control_note(channel_id)}"
        )

    def stop_engine_game(self, channel_id) -> Tuple[bool, str]:
        """Turn off local-engine mode for this channel. Board state is kept."""
        if channel_id not in self.engine_sessions:
            return False, "There's no active game in this channel."
        del self.engine_sessions[channel_id]
        self.save_engine_sessions()
        self._clear_clock(channel_id)
        return True, "Game stopped. The board position is still saved."

    def restart_engine_game(self, channel_id, elo=None, user_color: str = None, time_control="keep",
                            player_id=None) -> Tuple[bool, str]:
        """Reset the board and (re)start engine mode, keeping the previous elo/color unless a new one is given."""
        if not self.has_engine():
            return False, (
                "No local chess engine found on the server. Set `CHESS_ENGINE_PATH` "
                "(or `STOCKFISH_PATH`) in `.env`, or drop a UCI engine binary into "
                "`games/assets/engine/`."
            )
        if channel_id in self.pvp_sessions:
            del self.pvp_sessions[channel_id]
            self.save_pvp_sessions()
        previous_session = self.engine_sessions.get(channel_id, {})
        previous_elo = previous_session.get("elo", CHESS_ENGINE_DEFAULT_ELO)
        previous_player = previous_session.get("player_id")
        previous_color = self.get_user_color(channel_id)
        if user_color is not None and str(user_color).lower().startswith("b"):
            previous_color = "black"
        elif user_color is not None:
            previous_color = "white"
        final_elo = self._clamp_elo(elo) if elo is not None else previous_elo
        self.games[channel_id] = chess.Board()
        self.resigned[channel_id] = False
        # "keep" = reuse the previous game's time control, None = untimed, tuple = new one.
        tc = self.get_time_control(channel_id) if time_control == "keep" else time_control
        session = {"elo": final_elo, "user_color": previous_color}
        final_player = player_id if player_id is not None else previous_player
        if final_player is not None:
            session["player_id"] = int(final_player)
        if tc:
            session["tc"] = [tc[0], tc[1]]
        self.engine_sessions[channel_id] = session
        self._init_clock(channel_id)
        self.save_games()
        self.save_engine_sessions()
        elo_text = ("⚡ Arona 1 elo 🐱" if final_elo == MITTENS_ELO else f"~**{shown_elo(final_elo)} ELO**")
        return True, (
            f"Chess game restarted! You're **{'White' if previous_color == 'white' else 'Black'}**, "
            f"Arona is **{'Black' if previous_color == 'white' else 'White'}** — {elo_text}."
            f"{self._time_control_note(channel_id)}"
        )

    def resign_game(self, channel_id, resigning_side: str = None) -> Tuple[bool, str]:
        """
        End the game immediately by resignation. For engine games (resigning_side
        left None) the human always resigns and Arona wins. For PvP games pass
        resigning_side='white' or 'black' so the winner can be named.
        Unlike stop_engine_game/stop_pvp_game, this properly terminates the game
        so the interactive board stops offering moves.
        """
        if not self.is_engine_game(channel_id) and not self.is_pvp_game(channel_id):
            return False, "There's no active game running in this channel to resign from."
        if self.is_game_over(channel_id):
            return False, "The game is already over."
        self.resigned[channel_id] = resigning_side or True
        self.save_games()
        if self.is_pvp_game(channel_id) and resigning_side in ("white", "black"):
            white_id, black_id = self.get_pvp_players(channel_id)
            winner_id = black_id if resigning_side == "white" else white_id
            return True, f"<@{winner_id}> wins by resignation!"
        return True, "You resigned — Arona wins!"

    def is_game_over(self, channel_id) -> bool:
        """Board-level game over, or the human already resigned."""
        board = self._get_game(channel_id)
        self._check_flag(channel_id)
        return board_over(board) or bool(self.resigned.get(channel_id)) or self._flagged_side(channel_id) is not None

    def _get_engine_lock(self, channel_id) -> asyncio.Lock:
        lock = self._engine_locks.get(channel_id)
        if lock is None:
            lock = asyncio.Lock()
            self._engine_locks[channel_id] = lock
        return lock

    def is_arona_turn(self, channel_id) -> bool:
        if not self.is_engine_game(channel_id):
            return False
        user = chess.WHITE if self.get_user_color(channel_id) == "white" else chess.BLACK
        return self._get_game(channel_id).turn != user

    def needs_engine_move(self, channel_id) -> bool:
        """Arona's turn but nobody is computing her move (engine error, bot restart)."""
        return (self.has_engine() and self.is_arona_turn(channel_id)
                and not self.is_game_over(channel_id)
                and not self._get_engine_lock(channel_id).locked())

    def play_user_move(self, channel_id, move_str: str) -> Tuple[bool, str, Optional[chess.Move]]:
        """
        Apply a single move from the human player (White) to the board.
        Used by the local-engine flow (!arona chess move ...) — separate from
        move(), which is the Gemini-tool-facing entry point.
        """
        board = self._get_game(channel_id)
        self._check_flag(channel_id)
        if self._flagged_side(channel_id):
            return False, "Time's up — the game is already over.", None
        if self.is_game_over(channel_id):
            return False, "The game is already over. Use `!arona chess restart` to play again.", None
        if self.is_arona_turn(channel_id):
            return False, "It's Arona's turn — wait for her move.", None

        clean_move = move_str.strip()
        if not clean_move:
            return False, "No move provided.", None

        if self._is_promotion_move(board, clean_move.replace("-", "")) and len(clean_move.replace("-", "")) < 5:
            return False, "Pawn promotion detected. Specify the piece, e.g. `a7a8q` (Q/R/B/N).", None

        try:
            move = self._parse_move(board, clean_move)
        except ValueError:
            return False, f"`{clean_move}`: invalid move format (tried UCI, SAN, and extended notation).", None

        if move not in board.legal_moves:
            reason = self._describe_illegal_move(board, move)
            extra = f" {reason}" if reason else ""
            return False, f"`{clean_move}` is illegal.{extra}", None

        mover = "white" if board.turn == chess.WHITE else "black"
        plies_before = len(board.move_stack)
        board.push(move)
        self.save_games()
        self._clock_on_move(channel_id, mover, plies_before)
        self._last_user_move_time[channel_id] = time.monotonic()

        status = f"You played: {clean_move}"
        outcome = draw_or_mate(board)
        if outcome == "checkmate":
            status += " — Checkmate! You win!"
        elif outcome:
            status += f" — Draw ({outcome})."
        elif board.is_check():
            status += " — Check!"
        return True, status, move

    def _engine_start_wait(self, channel_id) -> float:
        """
        Seconds left before the engine should start searching:
        CHESS_ENGINE_MOVE_TIME counted from when the user's move was applied,
        so the user gets a chance to actually see their own move on the board
        before Arona even begins thinking. The engine is then free to search
        as long as it wants (only a generous safety ceiling applies, config
        CHESS_ENGINE_THINK_TIME).
        """
        stored = self._last_user_move_time.get(channel_id)
        if stored is None:
            return 0.0
        elapsed = max(0.0, time.monotonic() - stored)
        return max(0.0, float(CHESS_ENGINE_MOVE_TIME) - elapsed)

    async def _set_strength(self, engine, elo: int):
        """Up to Stockfish's own UCI_Elo ceiling: limited to `elo`. Above it: full power."""
        opt = engine.options.get("UCI_Elo")
        ceiling = getattr(opt, "max", None) or FULL_POWER_ABOVE
        full = elo > ceiling or elo == MITTENS_ELO
        options = {}
        if "UCI_LimitStrength" in engine.options:
            options["UCI_LimitStrength"] = not full
        if opt is not None and not full:
            options["UCI_Elo"] = max(getattr(opt, "min", None) or CHESS_ENGINE_MIN_ELO, elo)
        if full:
            if "Threads" in engine.options:
                options["Threads"] = max(1, min(CHESS_FULL_POWER_THREADS, os.cpu_count() or 1))
            if "Hash" in engine.options:
                options["Hash"] = CHESS_FULL_POWER_HASH_MB
        if options:
            await engine.configure(options)

    def _full_power_time(self, elo: int) -> float:
        """Time cap in seconds per move at full power; Mittens (Elo 1) gets double."""
        if elo == MITTENS_ELO:
            return CHESS_MITTENS_TIME
        return CHESS_FULL_POWER_TIME

    def _dynamic_think_time(self, board) -> float:
        """
        Pick how long (seconds) the engine should search this position.
        Simple/quiet positions get a short budget so replies feel instant;
        messy, material-rich positions get more time. Always bounded by
        CHESS_ENGINE_THINK_TIME so a tricky move never hangs the channel.
        """
        legal_count = sum(1 for _ in board.legal_moves)
        material = sum(piece.piece_type for piece in board.piece_map().values())
        target = 0.15 + legal_count * 0.01 + material * 0.004
        if board.is_check():
            target += 0.5
        if board.is_game_over():
            target = 0.1
        return max(0.1, min(target, float(CHESS_ENGINE_THINK_TIME)))

    async def engine_play_move(self, channel_id) -> Tuple[bool, str, Optional[chess.Move]]:
        """
        Ask the local engine to compute and push a move for Black in this
        channel's board. Spawns and quits the engine process per call —
        simpler and safer than keeping long-lived engine processes around
        for a Discord bot with many channels.
        """
        if not self.has_engine():
            return False, "No local chess engine available.", None

        board = self._get_game(channel_id)
        if board_over(board) or self.resigned.get(channel_id):
            return False, "Game is already over.", None
        self._check_flag(channel_id)
        if self._flagged_side(channel_id):
            return False, "Time's up — the game is already over.", None

        elo = self.get_engine_elo(channel_id) or CHESS_ENGINE_DEFAULT_ELO
        full_power = elo > FULL_POWER_ABOVE or elo == MITTENS_ELO
        lock = self._get_engine_lock(channel_id)

        async with lock:
            # Pause so the user actually sees their move on the board before Arona
            # starts searching (the remaining CHESS_ENGINE_MOVE_TIME window).
            start_wait = 0 if full_power else self._engine_start_wait(channel_id)
            if start_wait > 0:
                await asyncio.sleep(start_wait)

            plies_before = len(board.move_stack)

            def stale() -> bool:
                """Resigned, restarted, stopped or already moved while we were waiting."""
                return (self.games.get(channel_id) is not board or len(board.move_stack) != plies_before
                        or not self.is_engine_game(channel_id) or bool(self.resigned.get(channel_id))
                        or board_over(board))

            if stale() or not self.is_arona_turn(channel_id):
                return True, self.get_game_result_text(channel_id), None
            engine = None
            try:
                if not full_power:
                    transport, engine = await chess.engine.popen_uci(self.engine_path)
            except Exception as e:
                console.log(f"Failed to start chess engine at {self.engine_path}: {e}", "ERROR")
                return False, f"Failed to start the chess engine: {e}", None

            try:
                if engine is not None:
                    await self._set_strength(engine, elo)

                # Search for a complexity-scaled amount of time: simple moves play out
                # almost instantly, tricky positions get more thinking room, and
                # CHESS_ENGINE_THINK_TIME is a safety ceiling.
                full_power = elo > FULL_POWER_ABOVE or elo == MITTENS_ELO
                think = self._full_power_time(elo) if full_power else self._dynamic_think_time(board)
                engine_color = "white" if board.turn == chess.WHITE else "black"
                clock_left = self._clock_remaining(channel_id, engine_color)
                if clock_left is not None:
                    # Never burn more than a small slice of the remaining clock on one move.
                    think = max(0.05, min(think, clock_left * 0.08))
                try:
                    if full_power:  # no Arona style at full power: it trades strength for personality
                        move = await chess_full.play(self.engine_path, board, think, channel_id)
                    else:
                        move = await choose_move(engine, board, elo, think)
                except Exception as e:
                    console.log(f"Arona move failed, using plain engine move: {e}", "WARN")
                    if engine is None:  # full power has no per-move engine yet
                        transport, engine = await chess.engine.popen_uci(self.engine_path)
                    move = (await engine.play(board, chess.engine.Limit(time=think))).move
                if move is None:
                    return False, "Engine returned no move (game likely over).", None

                self._check_flag(channel_id)
                if self._flagged_side(channel_id):
                    return True, "Arona ran out of time!", None
                if stale():
                    return True, self.get_game_result_text(channel_id), None

                board.push(move)
                self.save_games()

                self._clock_on_move(channel_id, engine_color, plies_before)
                status = f"Arona played: {move.uci()}"
                outcome = draw_or_mate(board)
                if outcome == "checkmate":
                    status += " — Checkmate! Arona wins."
                elif outcome:
                    status += f" — Draw ({outcome})."
                elif board.is_check():
                    status += " — Check!"
                return True, status, move
            except Exception as e:
                console.log(f"Arona move error: {e}", "ERROR")
                return False, f"Arona failed to produce a move: {e}", None
            finally:
                try:
                    if engine is not None:
                        await engine.quit()
                except Exception:
                    pass

    async def engine_hint(self, channel_id, time_limit: float = 1.0) -> Optional[str]:
        """
        Ask the local engine for a suggested move in this channel WITHOUT pushing
        it to the board — purely a hint for the interactive web board UI. Returns
        the move in UCI (e.g. 'e2e4') or None if there is nothing to hint about.
        """
        if not self.has_engine():
            return None
        board = self._get_game(channel_id)
        if self.is_game_over(channel_id):
            return None
        elo = self.get_engine_elo(channel_id) or CHESS_ENGINE_DEFAULT_ELO
        lock = self._get_engine_lock(channel_id)
        if lock.locked():
            # Arona is already searching a real reply — don't stack a hint search on top.
            return None
        async with lock:
            try:
                transport, engine = await chess.engine.popen_uci(self.engine_path)
            except Exception as e:
                console.log(f"Failed to start chess engine for hint in {channel_id}: {e}", "ERROR")
                return None
            try:
                await self._set_strength(engine, elo)
                result = await engine.play(board, chess.engine.Limit(time=time_limit))
                hint = result.move
                if hint is not None and hint in board.legal_moves:
                    return hint.uci()
                return None
            except Exception as e:
                console.log(f"Arona hint error: {e}", "ERROR")
                return None
            finally:
                try:
                    await engine.quit()
                except Exception:
                    pass

    def _get_game(self, channel_id):
        """Get or create a chess game for a specific channel."""
        if channel_id not in self.games:
            self.games[channel_id] = chess.Board()
        return self.games[channel_id]

    def get_movable_squares(self, channel_id) -> list:
        """
        Square names (e.g. 'e2') that have at least one legal move for the side to
        move right now. Used to build the "from" picker in the interactive button
        board — capped to 25 since that's Discord's max Select option count (in
        practice a side never has more than 16 pieces, so this never actually bites).
        """
        board = self._get_game(channel_id)
        squares = set()
        for move in board.legal_moves:
            squares.add(chess.square_name(move.from_square))
        return sorted(squares, key=lambda s: (s[1], s[0]))[:25]

    def get_legal_targets(self, channel_id, from_square: str) -> list:
        """
        [(to_square_name, is_promotion), ...] for every legal move starting at
        from_square. Promotion variants (e.g. a7a8q/r/b/n) collapse into one
        (to_square, True) entry — the actual piece is chosen in a follow-up step.
        """
        board = self._get_game(channel_id)
        try:
            from_sq = chess.parse_square(from_square)
        except ValueError:
            return []
        seen = {}
        for move in board.legal_moves:
            if move.from_square != from_sq:
                continue
            to_name = chess.square_name(move.to_square)
            seen[to_name] = seen.get(to_name, False) or (move.promotion is not None)
        return sorted(seen.items(), key=lambda kv: (kv[0][1], kv[0][0]))

    def reset_game(self, channel_id):
        """Reset the chess board for a specific channel."""
        self.games[channel_id] = chess.Board()
        self.resigned[channel_id] = False
        self.save_games()
        return f"Board in channel <#{channel_id}> has been reset! White moves first."
    
    def _parse_move(self, board, move_str: str):
        """
        Try to parse a move string in multiple formats:
        - UCI:              e2e4, a7a8q
        - SAN:             Nf6, dxe5, O-O, O-O-O, e4, Nbd7
        - Long algebraic:  Ng8f6, Ng8xf6, e2-e4, e2xe4
        - ICCF numeric:    5254 (file+rank, 1-indexed)
        - Descriptive:     N-KB3 (loose, best-effort)
        Returns a chess.Move or raises ValueError.
        """
        s = move_str.strip()
        candidates = []

        def add(c):
            if c and c not in candidates:
                candidates.append(c)

        add(s)

        # Strip capture 'x' -> UCI candidate (d5xe5 -> d5e5, Ng8xf6 -> Ng8f6)
        if 'x' in s.lower():
            add(re.sub(r'[xX]', '', s))

        # Strip dash separator (e2-e4 -> e2e4, e2-e4-q -> e2e4q)
        if '-' in s and not s.upper().startswith('O'):
            add(s.replace('-', ''))

        # Long algebraic with piece prefix: Ng8f6, Bg5f4, Rh1e1 -> g8f6, g5f4, h1e1
        m = re.match(r'^[NBRQK]([a-h][1-8])x?([a-h][1-8])([qrbnQRBN]?)$', s)
        if m:
            add(m.group(1).lower() + m.group(2).lower() + m.group(3).lower())

        # ICCF numeric: 5254 -> e2e4 (file 1-8 maps to a-h, rank as-is)
        m = re.match(r'^([1-8])([1-8])([1-8])([1-8])([1-5]?)$', s)
        if m:
            file_map = {1:'a',2:'b',3:'c',4:'d',5:'e',6:'f',7:'g',8:'h'}
            uci = (file_map[int(m.group(1))] + m.group(2) +
                   file_map[int(m.group(3))] + m.group(4) + m.group(5))
            promo_map = {'1':'q','2':'r','3':'b','4':'n','5':'(invalid)'}
            if m.group(5) in promo_map and promo_map[m.group(5)] != '(invalid)':
                uci = uci[:-1] + promo_map[m.group(5)]
            add(uci)

        # Try all UCI candidates first — pure parsing, legality checked by caller
        for candidate in candidates:
            try:
                return chess.Move.from_uci(candidate.lower())
            except ValueError:
                pass

        # SAN fallback covers: Nf6, dxe5, O-O, Nbd7, e4+, Qxf7#, etc.
        for candidate in candidates:
            try:
                return board.parse_san(candidate)
            except (ValueError, chess.InvalidMoveError, chess.AmbiguousMoveError,
                    chess.IllegalMoveError):
                pass

        raise ValueError(f"Cannot parse move: {move_str}")

    def _is_promotion_move(self, board, uci_move: str) -> bool:
        """Check if a move would result in pawn promotion (reaches last rank)."""
        if len(uci_move) < 4:
            return False
        try:
            from_sq = chess.parse_square(uci_move[:2])
            to_sq = chess.parse_square(uci_move[2:4])
            piece = board.piece_at(from_sq)
            if piece and piece.piece_type == chess.PAWN:
                to_rank = chess.square_rank(to_sq)
                if (piece.color == chess.WHITE and to_rank == 7) or (piece.color == chess.BLACK and to_rank == 0):
                    return True
        except:
            pass
        return False

    def _describe_illegal_move(self, board, move):
        piece = board.piece_at(move.from_square)
        if piece is None:
            return f"No piece on {chess.square_name(move.from_square)}."

        if piece.color != board.turn:
            side = 'White' if board.turn == chess.WHITE else 'Black'
            piece_side = 'White' if piece.color == chess.WHITE else 'Black'
            return f"It's {side}'s turn, but the piece on {chess.square_name(move.from_square)} is {piece_side}."

        if piece.piece_type == chess.PAWN:
            from_file = chess.square_file(move.from_square)
            to_file = chess.square_file(move.to_square)
            from_rank = chess.square_rank(move.from_square)
            to_rank = chess.square_rank(move.to_square)
            file_diff = abs(from_file - to_file)
            rank_diff = to_rank - from_rank if piece.color == chess.WHITE else from_rank - to_rank

            if file_diff == 1 and rank_diff == 0:
                return f"Illegal pawn move from {chess.square_name(move.from_square)} to {chess.square_name(move.to_square)}: pawns cannot move sideways."
            if file_diff == 0 and rank_diff <= 0:
                return f"Illegal pawn move from {chess.square_name(move.from_square)} to {chess.square_name(move.to_square)}: pawns must move forward."
            if file_diff == 0 and rank_diff > 2:
                return f"Illegal pawn move from {chess.square_name(move.from_square)} to {chess.square_name(move.to_square)}: pawns can move one square forward, or two from the starting rank."
            if file_diff == 1 and rank_diff > 1:
                return f"Illegal pawn capture from {chess.square_name(move.from_square)} to {chess.square_name(move.to_square)}: pawn captures only one square diagonally."

        return None

    def get_promotion_message(self, channel_id) -> str:
        """Generate a Discord message asking user to choose promotion piece."""
        board = self._get_game(channel_id)
        turn = "White" if board.turn == chess.WHITE else "Black"
        return f"{turn}'s pawn reached the last rank! Please choose a piece to promote to.";

    def move(self, channel_id, uci_move: str):
        """
        Execute one or two moves for a specific channel.
        Accepts single move or two moves separated by space/comma (user move, then bot move).
        Returns (Success, Message, LastMoveObject)
        """
        board = self._get_game(channel_id)
        if self.is_game_over(channel_id):
            return False, "The game is already over. Reset the board to start a new one.", None
        try:
            moves_input = uci_move.strip()
            moves_list = [m.strip() for m in moves_input.replace(",", " ").split() if m.strip()]
            
            if not moves_list:
                return False, "No moves provided.", None
            
            last_move = None
            status_messages = []
            
            for i, clean_move in enumerate(moves_list[:2]):
                if self._is_promotion_move(board, clean_move.replace("-", "")):
                    if len(clean_move.replace("-", "")) < 5:
                        return False, f"Move {i+1}: Pawn promotion detected. Specify piece: e.g., a7a8q (Q/R/B/N).", None
                
                try:
                    move = self._parse_move(board, clean_move)
                except ValueError:
                    return False, f"Move {i+1} `{clean_move}`: Invalid move format (tried UCI, SAN, and extended notation).", None
                
                if move not in board.legal_moves:
                    reason = self._describe_illegal_move(board, move)
                    extra = f" {reason}" if reason else ""
                    return False, f"Move {i+1} `{clean_move}` is illegal.{extra}", None
                
                board.push(move)
                last_move = move
                
                player = "User" if i == 0 else "Arona"
                status = f"{player}: {clean_move}"
                
                outcome = draw_or_mate(board)
                if outcome:
                    status += " - Checkmate! Game over." if outcome == "checkmate" else f" - Draw ({outcome}). Game over."
                    # Engine/PvP games keep the final position, like every other move path.
                    if not (self.is_engine_game(channel_id) or self.is_pvp_game(channel_id)):
                        self.save_games()          # record the finished game before replacing it
                        self.reset_game(channel_id)
                        status += " The board has been reset."
                    status_messages.append(status)
                    break
                if board.is_check():
                    status += " - Check!"
                
                if player == "User":
                    status += "\nArona's turn now! Call this function again to make your move."
                status_messages.append(status)
            
            combined_status = " | ".join(status_messages)
            self.save_games()
            return True, combined_status, last_move
        except Exception as e:
            return False, f"Error executing moves: {e}", None

    def _get_coord_font(self, size: int = 10):
        """A small TrueType font for the coordinate labels (falls back to default)."""
        if self._coord_font is not None:
            return self._coord_font
        for path in (
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        ):
            try:
                if os.path.exists(path):
                    self._coord_font = ImageFont.truetype(path, size)
                    break
            except Exception:
                continue
        if self._coord_font is None:
            self._coord_font = ImageFont.load_default()
        return self._coord_font

    def _get_board_base(self, black_view: bool = False):
        """Cached pre-rendered empty board: 64 colored squares + mini coordinate labels.

        black_view=True builds the board from Black's point of view (Black pieces
        at the bottom, a-file on the right) with the rank/file labels redrawn
        right-side up — not just a 180-degree rotation, which would leave the
        text upside down.
        """
        key = "base_black" if black_view else "base"
        base = self._board_base_cache.get(key)
        if base is None:
            sq = self.SQ
            base = Image.new("RGB", (self.TOTAL_W, self.TOTAL_H), self.COLOR_LIGHT)
            draw = ImageDraw.Draw(base)

            for r in range(8):
                for c in range(8):
                    color = self.COLOR_LIGHT if (r + c) % 2 == 0 else self.COLOR_DARK
                    x0 = c * sq
                    y0 = r * sq
                    draw.rectangle([x0, y0, x0 + sq, y0 + sq], fill=color)

            font = self._get_coord_font()
            for r in range(8):
                # Left-column rank label: 8..1 top-down in White view, 1..8 in Black view.
                rank_label = str(8 - r) if not black_view else str(r + 1)
                square_color = self.COLOR_LIGHT if r % 2 == 0 else self.COLOR_DARK
                draw.text(
                    (2, r * sq + 1), rank_label, font=font,
                    fill="#1F1F1F" if square_color == self.COLOR_LIGHT else "#EBECD0",
                )
            for c in range(8):
                # Bottom-row file label: a..h left-to-right in White view, h..a in Black view.
                file_label = chr(ord('a') + c) if not black_view else chr(ord('a') + (7 - c))
                # The label sits on the bottom row; compute that square's color:
                # light if (7 - rank + file) % 2 == 0, with rank=0 and file=c in White
                # view, rank=7 and file=7-c in Black view.
                if not black_view:
                    square_color = self.COLOR_LIGHT if (7 + c) % 2 == 0 else self.COLOR_DARK
                else:
                    square_color = self.COLOR_LIGHT if (7 - c) % 2 == 0 else self.COLOR_DARK
                draw.text(
                    (c * sq + 2, 7 * sq + sq - 11), file_label, font=font,
                    fill="#1F1F1F" if square_color == self.COLOR_LIGHT else "#EBECD0",
                )

            self._board_base_cache[key] = base
        return base

    def _get_piece_sprite(self, symbol: str, size: int):
        """Cached resized piece sprite (avoids re-resizing LANCZOS on every render)."""
        key = (symbol, size)
        sprite = self._piece_cache.get(key)
        if sprite is None:
            piece_img = self.piece_images.get(symbol)
            if piece_img is None:
                return None
            sprite = piece_img.resize((size, size), Image.Resampling.LANCZOS)
            self._piece_cache[key] = sprite
        return sprite

    def render_board_image(self, channel_id, highlight_from: str = None, highlight_targets: list = None,
                           black_view: Optional[bool] = None):
        """
        Render the board to a PIL image. Highlights:
        - highlight_from: square tinted as the currently-selected piece.
        - highlight_targets: dot on empty squares, ring around capture squares.
        When a piece is selected the last-move highlight is skipped so the two
        never clash on the board.
        black_view=None auto-flips to the side-to-move (PvP) or the human's
        color (engine game); pass True/False to force a specific perspective.
        """
        board = self._get_game(channel_id)
        if black_view is None:
            black_view = self.get_board_perspective(channel_id)
        sq = self.SQ
        piece_size = int(sq * 0.85)

        img = self._get_board_base(black_view).copy()
        draw = ImageDraw.Draw(img, "RGBA")

        def gx(c):
            return self.OFF_X + c * sq

        def gy(r):
            return self.OFF_Y + r * sq

        def rc(sqi):
            """(col, row) on the image for a board square, honoring perspective."""
            c, r = chess.square_file(sqi), 7 - chess.square_rank(sqi)
            if black_view:
                c, r = 7 - c, 7 - r
            return c, r

        if not highlight_from and len(board.move_stack) > 0:
            last_move = board.peek()
            for sqi in [last_move.from_square, last_move.to_square]:
                c, r = rc(sqi)
                draw.rectangle([gx(c), gy(r), gx(c) + sq, gy(r) + sq], fill=self.COLOR_HIGHLIGHT)

        if highlight_from:
            try:
                sqi = chess.parse_square(highlight_from)
                c, r = rc(sqi)
                draw.rectangle([gx(c), gy(r), gx(c) + sq, gy(r) + sq], fill=self.COLOR_SELECT)
            except ValueError:
                pass

        if highlight_targets:
            for name in highlight_targets:
                try:
                    sqi = chess.parse_square(name)
                except ValueError:
                    continue
                c, r = rc(sqi)
                if board.piece_at(sqi):
                    draw.ellipse(
                        [gx(c) + 4, gy(r) + 4, gx(c) + sq - 4, gy(r) + sq - 4],
                        outline=self.COLOR_TARGET, width=4
                    )
                else:
                    cx, cy = gx(c) + sq // 2, gy(r) + sq // 2
                    radius = sq // 6
                    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=self.COLOR_TARGET)

        for sqi in chess.SQUARES:
            piece = board.piece_at(sqi)
            if piece:
                symbol = piece.symbol()
                c, r = rc(sqi)

                sprite = self._get_piece_sprite(symbol, piece_size)
                if sprite is None:
                    continue

                x_offset = gx(c) + (sq - piece_size) // 2
                y_offset = gy(r) + (sq - piece_size) // 2

                img.paste(sprite, (x_offset, y_offset), sprite)

        return img

    def get_board_image_bytes(self, channel_id, **kwargs) -> bytes:
        """Raw PNG bytes — the fast path for the interactive UI (no base64 round-trip)."""
        buffered = io.BytesIO()
        self.render_board_image(channel_id, **kwargs).save(buffered, format="PNG")
        return buffered.getvalue()

    def get_board_image_base64(self, channel_id, highlight_from: str = None, highlight_targets: list = None,
                           black_view: Optional[bool] = None):
        return base64.b64encode(
            self.get_board_image_bytes(channel_id, highlight_from=highlight_from,
                                       highlight_targets=highlight_targets, black_view=black_view)
        ).decode("utf-8")

    def promote_pawn(self, channel_id, last_move_uci: str, promotion_choice: str) -> Tuple[bool, str]:
        """
        Apply pawn promotion with user's chosen piece.
        promotion_choice: 'q', 'r', 'b', or 'n'
        """
        board = self._get_game(channel_id)
        promotion_map = {'q': chess.QUEEN, 'r': chess.ROOK, 'b': chess.BISHOP, 'n': chess.KNIGHT}
        
        choice_lower = promotion_choice.lower().strip()
        if choice_lower not in promotion_map:
            return False, f"Invalid promotion choice '{promotion_choice}'. Use q/r/b/n."
        
        piece_names = {'q': 'Queen', 'r': 'Rook', 'b': 'Bishop', 'n': 'Knight'}
        promotion_piece = promotion_map[choice_lower]
        
        try:
            uci_move_with_promotion = f"{last_move_uci}{choice_lower}"
            move = board.parse_uci(uci_move_with_promotion)
            
            if move in board.legal_moves:
                board.push(move)
                status = f"Pawn promoted to {piece_names[choice_lower]}!"
                self.save_games()
                return True, status
            return False, "Promotion move is not legal."
        except Exception as e:
            return False, f"Error applying promotion: {e}"
    
    def get_game_status_text(self, channel_id):
        """Get FEN or text description for Gemini to understand board state"""
        board = self._get_game(channel_id)
        return f"Current FEN: {board.fen()}\nIs Check: {board.is_check()}\nTurn: {'White' if board.turn == chess.WHITE else 'Black'}"

    def get_pgn_record(self, channel_id, scope: str = "auto"):
        """Return a history snapshot for PGN export (scope: auto|current|last)."""
        self._record_history()
        entry = self.history.get(str(channel_id)) or {}
        current = entry.get("current")
        last = entry.get("last")
        if scope == "current":
            rec = current
        elif scope == "last":
            rec = last
        else:
            rec = current if (current and current.get("moves")) else last
        return dict(rec) if rec else None

    def get_history_text(self, channel_id) -> str:
        """What Arona reads in chat: current position and moves, plus the last finished game."""
        def describe(snap):
            if snap["mode"] == "pvp":
                players = f"PvP: White <@{snap['white']}>, Black <@{snap['black']}>"
            else:
                arona = "Black" if snap["user_color"] == "white" else "White"
                elo = f" (~{shown_elo(snap['elo'])} ELO)" if snap["elo"] else ""
                players = f"Sensei played {snap['user_color'].title()}, Arona played {arona}{elo}"
            return f"{players}\nMoves: {snap['pgn'] or '(none yet)'}"

        board = self._get_game(channel_id)
        current = self._snapshot(channel_id, board)
        lines = [self.get_game_status_text(channel_id), describe(current)]
        if current["result"]:
            lines.append(f"Result: {current['result']}")
        else:
            lines.append("Legal moves (UCI): " + " ".join(m.uci() for m in board.legal_moves))
        last = (self.history.get(str(channel_id)) or {}).get("last")
        if last and not (current["result"] and last["moves"] == current["moves"]):
            lines += ["", f"== Last finished game (ended {last['ended_at']}) ==", describe(last),
                      f"Result: {last['result'] or 'not finished, a new game replaced it'}",
                      f"Final FEN: {last['final_fen']}"]
        return "\n".join(lines)

    def preload_assets(self):
        """Public method to (re)load piece images into memory. Idempotent."""
        # Re-run the loader to ensure images are in memory at startup
        try:
            self._load_piece_images()
            return True
        except Exception:
            return False
    def get_turn(self, channel_id) -> str:
        board = self._get_game(channel_id)
        if self.is_pvp_game(channel_id):
            white_id, black_id = self.get_pvp_players(channel_id)
            side_id = white_id if board.turn == chess.WHITE else black_id
            color = "White" if board.turn == chess.WHITE else "Black"
            return f"{color} (<@{side_id}>)"
        user_color = self.get_user_color(channel_id)
        if board.turn == (chess.WHITE if user_color == "white" else chess.BLACK):
            return "White (You)" if user_color == "white" else "Black (You)"
        return "Black (Arona AI)" if user_color == "white" else "White (Arona AI)"

chess_manager = DiscordChessManager()
