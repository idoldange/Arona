"""PGN export helpers for Arona chess games (Discord command, review UI, Activity)."""
from __future__ import annotations

import re
from datetime import datetime

import chess

START_FEN = chess.STARTING_FEN
RESULT_TOKENS = ("1-0", "0-1", "1/2-1/2", "*")


def _safe_date(record) -> str:
    raw = str(record.get("ended_at") or "")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m:
        return f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
    return datetime.now().strftime("%Y.%m.%d")


def _timestamp(record) -> str:
    raw = str(record.get("ended_at") or "")
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", raw)
    if m:
        return f"{m.group(1)}{m.group(2)}{m.group(3)}-{m.group(4)}{m.group(5)}"
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _tag(value) -> str:
    text = str(value if value is not None else "")
    text = text.replace("\\", "\\\\").replace('"', '\\"')
    return text.replace("\n", " ").replace("\r", " ").strip()


def _slug(value) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "")).strip("._-")
    return (text[:30] or "player")


def derive_result(record: dict) -> str:
    val = str(record.get("pgn_result") or "").strip()
    if val in RESULT_TOKENS:
        return val
    result = str(record.get("result") or "").strip()
    low = result.lower()
    if not low:
        return "*"
    if ("draw" in low or "stalemate" in low or "insufficient" in low
            or "repetition" in low or "fifty" in low or "50-move" in low):
        return "1/2-1/2"
    if "arona wins" in low:
        return "0-1" if record.get("user_color") == "white" else "1-0"
    if "black wins" in low:
        return "0-1"
    if "white wins" in low:
        return "1-0"
    try:
        board = chess.Board(record.get("start_fen") or START_FEN)
        for raw in record.get("moves") or []:
            move = chess.Move.from_uci(str(raw))
            if move not in board.legal_moves:
                break
            board.push(move)
        if board.is_checkmate():
            return "0-1" if board.turn == chess.WHITE else "1-0"
        if (board.is_stalemate() or board.is_insufficient_material()
                or board.is_seventyfive_moves() or board.is_fivefold_repetition()
                or board.can_claim_fifty_moves() or board.can_claim_threefold_repetition()):
            return "1/2-1/2"
    except Exception:
        pass
    return "*"


def derive_termination(record: dict) -> str:
    stored = str(record.get("termination") or "").strip()
    if stored:
        return stored
    result = str(record.get("result") or "").strip()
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


def site_label(guild=None, channel=None) -> str:
    parts = []
    if guild is not None and getattr(guild, "name", None):
        parts.append(str(guild.name))
    if channel is not None:
        cname = getattr(channel, "name", None)
        if cname:
            parts.append(f"#{cname}")
        else:
            cid = getattr(channel, "id", None)
            if cid is not None:
                parts.append(f"channel {cid}")
    return " / ".join(parts) or "Discord"


async def names_for_record(record: dict, guild=None, client=None):
    """Resolve display names for both PGN seats (best effort, never raises)."""
    async def resolve(uid):
        if uid in (None, "", 0, "0"):
            return None
        try:
            uid = int(uid)
        except Exception:
            return None
        user = None
        if guild is not None:
            getter = getattr(guild, "get_member", None)
            if getter:
                try:
                    user = getter(uid)
                except Exception:
                    user = None
        if user is None and client is not None:
            getter = getattr(client, "get_user", None)
            if getter:
                try:
                    user = getter(uid)
                except Exception:
                    user = None
            if user is None:
                fetch = getattr(client, "fetch_user", None)
                if fetch:
                    try:
                        user = await fetch(uid)
                    except Exception:
                        user = None
        if user is not None:
            return getattr(user, "display_name", None) or getattr(user, "name", None)
        return f"Player {uid}"

    if record.get("mode") == "pvp":
        white = await resolve(record.get("white")) or "White"
        black = await resolve(record.get("black")) or "Black"
        return white, black
    human = await resolve(record.get("player_id")) or "Sensei"
    if record.get("user_color") == "black":
        return "Arona", human
    return human, "Arona"


def build_pgn(record: dict, white_name: str = None, black_name: str = None,
              event: str = None, site: str = None, date: str = None) -> str:
    if not record:
        raise ValueError("No game record")
    mode = record.get("mode") or "engine"
    if mode == "pvp":
        white_name = white_name or (f"Player {record['white']}" if record.get("white") else "White")
        black_name = black_name or (f"Player {record['black']}" if record.get("black") else "Black")
    else:
        human = "Sensei"
        if record.get("user_color") == "black":
            white_name = white_name or "Arona"
            black_name = black_name or human
        else:
            white_name = white_name or human
            black_name = black_name or "Arona"

    start_fen = record.get("start_fen") or START_FEN
    board = chess.Board(start_fen)
    tokens = []
    for raw in record.get("moves") or []:
        try:
            move = chess.Move.from_uci(str(raw))
        except Exception:
            break
        if move not in board.legal_moves:
            break
        try:
            san = board.san(move)
        except Exception:
            san = str(raw)
        if board.turn == chess.WHITE:
            tokens.append(f"{board.fullmove_number}. {san}")
        elif not tokens:
            tokens.append(f"{board.fullmove_number}... {san}")
        else:
            tokens.append(san)
        board.push(move)

    result = derive_result(record)
    lines, cur = [], ""
    for tok in tokens + [result]:
        if not cur:
            cur = tok
        elif len(cur) + 1 + len(tok) > 80:
            lines.append(cur)
            cur = tok
        else:
            cur += " " + tok
    if cur:
        lines.append(cur)

    headers = [
        ("Event", event or "Arona Chess"),
        ("Site", site or "Discord"),
        ("Date", date or _safe_date(record)),
        ("Round", "-"),
        ("White", white_name),
        ("Black", black_name),
        ("Result", result),
        ("Termination", derive_termination(record)),
    ]
    tc = record.get("time_control")
    if tc:
        headers.append(("TimeControl", tc))
    if mode == "engine" and record.get("elo"):
        try:
            elo = int(record["elo"])
        except Exception:
            elo = None
        if elo:
            elo_key = "BlackElo" if record.get("user_color") == "white" else "WhiteElo"
            headers.append((elo_key, str(elo)))
    if start_fen != START_FEN:
        headers.append(("SetUp", "1"))
        headers.append(("FEN", start_fen))
    head = "\n".join(f'[{k} "{_tag(v)}"]' for k, v in headers)
    return head + "\n\n" + "\n".join(lines) + "\n"


def pgn_filename(record: dict, white_name: str, black_name: str) -> str:
    return f"arona_chess_{_timestamp(record)}_{_slug(white_name)}_vs_{_slug(black_name)}.pgn"
