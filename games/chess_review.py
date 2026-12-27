"""Easy-to-read game review, shared by Discord chat and the Activity.

Mistakes are measured in "winning chance" lost (not raw pawns), so a slightly slower move in a
won position is not called a blunder, and missed mates don't become "98 pawns".
"""
import asyncio
import hashlib
import json
import math
from io import BytesIO

import chess
import chess.engine
from PIL import Image, ImageDraw, ImageFont

from games.chess import chess_manager

MAX_PLIES = 300
LIMIT = chess.engine.Limit(depth=12, time=0.1)
LABELS = {  # key: (emoji, word, winning-chance points lost)
    "blunder": ("💀", "Big mistake", 30),
    "mistake": ("❌", "Mistake", 20),
    "inaccuracy": ("🤔", "Could be better", 10),
}
NAMES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
         chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}

_cache: dict = {}
_lock = asyncio.Lock()  # one review at a time, so reviews can't starve live games of CPU


class ReviewError(Exception):
    """Message is safe to show to users."""


def get_record(channel_id) -> "dict | None":
    """The newest game that is safe to review: never a game still being played (that would be cheating)."""
    chess_manager._record_history()
    entry = chess_manager.history.get(str(channel_id)) or {}
    current = entry.get("current")
    active = chess_manager.is_engine_game(channel_id) or chess_manager.is_pvp_game(channel_id)
    if current and current.get("moves") and (current.get("result") or not active):
        return current
    return entry.get("last")


def _describe(board: chess.Board, move: chess.Move) -> str:
    """'knight to f3' style wording."""
    if board.is_castling(move):
        return "castle"
    piece = board.piece_at(move.from_square)
    name = NAMES[piece.piece_type] if piece else "piece"
    verb = "takes on" if board.is_capture(move) else "to"
    text = f"{name} {verb} {chess.square_name(move.to_square)}"
    if move.promotion:
        text += f" and become a {NAMES[move.promotion]}"
    return text


def _material(board: chess.Board, color: chess.Color) -> int:
    return sum(VALUES[p.piece_type] * (1 if p.color == color else -1) for p in board.piece_map().values())


def _explain(before: chess.Board, move: chess.Move, best: "chess.Move | None",
             score_before: chess.engine.PovScore, score_after: chess.engine.PovScore, reply_line: list) -> str:
    """One plain sentence about why the move was bad. Only claims what the engine line shows."""
    mover = before.turn
    mate_before = score_before.pov(mover).mate()
    mate_after = score_after.pov(mover).mate()
    if mate_before is not None and mate_before > 0 and not (mate_after is not None and mate_after > 0):
        return "You had a way to force checkmate and missed it."
    if mate_after is not None and mate_after < 0 and not (mate_before is not None and mate_before < 0):
        return "This lets the other side force checkmate."

    after = before.copy()
    after.push(move)
    if reply_line and after.is_capture(reply_line[0]):
        line = after.copy()
        taken = line.piece_at(reply_line[0].to_square)
        # follow the captures until the trade is over, then count what is left
        for i, reply in enumerate(reply_line[:6]):
            if i and not line.is_capture(reply):
                break
            line.push(reply)
        if taken and _material(line, mover) - _material(before, mover) <= -1:
            return f"The other side can now win your {NAMES[taken.piece_type]} on {chess.square_name(reply_line[0].to_square)}."

    if best and before.is_capture(best):
        target = before.piece_at(best.to_square)
        if target and target.piece_type != chess.PAWN:
            return f"You could have taken the {NAMES[target.piece_type]} on {chess.square_name(best.to_square)}."
    return "There was a much better move."


def _win_chance(score: chess.engine.PovScore) -> float:
    """White's winning chance, 0-100."""
    white = score.white()
    if white.is_mate():
        mate = white.mate()
        return 100.0 if (mate > 0 or white == chess.engine.MateGiven) else 0.0
    cp = max(-2000, min(2000, white.score()))
    return 100 / (1 + math.exp(-0.00368208 * cp))


def _final_score(board: chess.Board) -> "chess.engine.PovScore | None":
    if board.is_checkmate():
        return chess.engine.PovScore(chess.engine.Mate(-0), board.turn)
    if board.is_stalemate() or board.is_insufficient_material():
        return chess.engine.PovScore(chess.engine.Cp(0), board.turn)
    return None


async def build_review(record: dict) -> dict:
    """JSON-friendly review of one history record. Raises ReviewError."""
    if not record or not record.get("moves"):
        raise ReviewError("No finished game to review yet.")
    key = hashlib.sha1(json.dumps([record["start_fen"], record["moves"], record.get("result")]).encode()).hexdigest()
    async with _lock:
        if key in _cache:
            return _cache[key]
        if not chess_manager.has_engine():
            raise ReviewError("The chess engine is not available, so I can't review this game.")
        ucis = record["moves"][:MAX_PLIES]
        board = chess.Board(record["start_fen"])
        boards, moves = [board.copy()], []
        for uci in ucis:
            move = chess.Move.from_uci(uci)
            board.push(move)
            moves.append(move)
            boards.append(board.copy())

        engine = None
        scores, lines = [], []
        try:
            _, engine = await chess.engine.popen_uci(chess_manager.engine_path)
            for position in boards:
                final = _final_score(position)
                if final is not None:
                    scores.append(final)
                    lines.append([])
                    continue
                info = await engine.analyse(position, LIMIT)
                scores.append(info["score"])
                lines.append(list(info.get("pv", [])))
        except Exception as e:
            raise ReviewError(f"The review failed: {e}") from e
        finally:
            if engine is not None:
                try:
                    await engine.quit()
                except Exception:
                    pass

        chances = [_win_chance(s) for s in scores]
        sides = {c: {"accuracy": [], "blunder": 0, "mistake": 0, "inaccuracy": 0} for c in ("white", "black")}
        plies = []
        for i, move in enumerate(moves):
            before, after = boards[i], boards[i + 1]
            color = "white" if before.turn == chess.WHITE else "black"
            sign = 1 if color == "white" else -1
            best = lines[i][0] if lines[i] else None
            lost = 0.0 if move == best else max(0.0, sign * (chances[i] - chances[i + 1]))
            sides[color]["accuracy"].append(max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * lost) - 3.1669)))
            label = next((k for k, (_, _, limit) in LABELS.items() if lost >= limit), None)
            item = {
                "ply": i + 1, "number": before.fullmove_number, "side": color, "san": before.san(move),
                "uci": move.uci(), "fen_before": before.fen(), "fen": after.fen(),
                "white_chance": round(chances[i + 1], 1), "label": label,
            }
            if label:
                sides[color][label] += 1
                emoji, word, _ = LABELS[label]
                item.update(emoji=emoji, word=word, lost=round(lost, 1),
                            text=_explain(before, move, best, scores[i], scores[i + 1], lines[i + 1]))
                if best:
                    item.update(best_uci=best.uci(), best_san=before.san(best), best_text=_describe(before, best))
            plies.append(item)

        for side in sides.values():
            values = side["accuracy"]
            side["accuracy"] = round(sum(values) / len(values)) if values else None
        result = record.get("result") or "Unfinished game."
        if result.startswith("You resigned"):
            result = f"{'White' if record.get('user_color') == 'white' else 'Black'} resigned."
        review = {
            "result": result, "start_fen": record["start_fen"], "sides": sides, "plies": plies,
            "mistakes": [p["ply"] - 1 for p in plies if p["label"]],
            "you": record.get("user_color") if record.get("mode") == "engine" else None,
            "truncated": len(record["moves"]) > MAX_PLIES,
        }
        review["tip"] = _tip(review)
        _cache[key] = review
        while len(_cache) > 30:
            _cache.pop(next(iter(_cache)))
        return review


def _tip(review: dict) -> str:
    """Arona's one-liner. Picked from the numbers, no model call."""
    color = review["you"]
    sides = [review["sides"][color]] if color else list(review["sides"].values())
    big = sum(s["blunder"] for s in sides)
    total = sum(s["blunder"] + s["mistake"] + s["inaccuracy"] for s in sides)
    if not total:
        return "Wow, a really clean game, Sensei!"
    if big >= 2:
        return "Before you move, check: can they take something for free?"
    if big == 1:
        return "Just one big slip, Sensei. Watch for that next time!"
    return "Pretty solid, Sensei! Only small things to fix."


def side_line(review: dict, color: str) -> str:
    s = review["sides"][color]
    you = " (you)" if review["you"] == color else (" (Arona)" if review["you"] else "")
    accuracy = "-" if s["accuracy"] is None else f"{s['accuracy']}%"
    return (f"**{color.title()}{you}**: {accuracy} good moves score\n"
            f"💀 {s['blunder']} big mistakes • ❌ {s['mistake']} mistakes • 🤔 {s['inaccuracy']} could be better")


def summary_text(review: dict) -> str:
    """Plain-text version (Activity result overlay)."""
    lines = [review["result"], f"Arona: {review['tip']}", ""]
    for color in ("white", "black"):
        lines.append(side_line(review, color).replace("**", ""))
    for index in review["mistakes"]:
        p = review["plies"][index]
        dots = "." if p["side"] == "white" else "..."
        lines.append(f"\n{p['emoji']} {p['number']}{dots} {p['san']} ({p['side']}): {p['text']}"
                     + (f" Better: {p['best_text']}." if p.get("best_text") else ""))
    return "\n".join(lines)


def _png(image: Image.Image) -> bytes:
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def graph_png(review: dict) -> bytes:
    """Who was winning: white area from the bottom, dots on the mistakes."""
    w, h = 640, 200
    image = Image.new("RGB", (w, h), (48, 46, 43))
    draw = ImageDraw.Draw(image)
    chances = [50.0] + [p["white_chance"] for p in review["plies"]]
    step = w / max(1, len(chances) - 1)
    points = [(i * step, h - c / 100 * h) for i, c in enumerate(chances)]
    draw.polygon([(0, h)] + points + [(points[-1][0], h)], fill=(232, 232, 230))
    draw.line([(0, h // 2), (w, h // 2)], fill=(128, 128, 128), width=1)
    colors = {"blunder": (220, 60, 60), "mistake": (235, 140, 40), "inaccuracy": (230, 200, 60)}
    for index in review["mistakes"]:
        x, y = points[index + 1]
        y = max(6, min(h - 6, y))
        draw.ellipse([x - 5, y - 5, x + 5, y + 5], fill=colors[review["plies"][index]["label"]])
    try:
        font = ImageFont.load_default(14)
    except TypeError:
        font = ImageFont.load_default()
    draw.text((6, 4), "UP = White is winning", fill=(150, 150, 150), font=font)
    draw.text((6, h - 20), "DOWN = Black is winning", fill=(110, 110, 110), font=font)
    return _png(image)


def position_png(review: dict, index: int) -> bytes:
    """Board before the mistake: red arrow = played, green arrow = better."""
    ply = review["plies"][index]
    board = chess.Board(ply["fen_before"])
    black_view = (review["you"] or ply["side"]) == "black"
    sq = chess_manager.SQ
    image = chess_manager._get_board_base(black_view).copy().convert("RGBA")
    size = int(sq * 0.85)

    def center(square):
        col, row = chess.square_file(square), 7 - chess.square_rank(square)
        if black_view:
            col, row = 7 - col, 7 - row
        return (chess_manager.OFF_X + col * sq + sq / 2, chess_manager.OFF_Y + row * sq + sq / 2)

    for square, piece in board.piece_map().items():
        sprite = chess_manager._get_piece_sprite(piece.symbol(), size)
        if sprite is not None:
            x, y = center(square)
            image.paste(sprite, (int(x - size / 2), int(y - size / 2)), sprite)

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    def arrow(uci, color):
        move = chess.Move.from_uci(uci)
        (x1, y1), (x2, y2) = center(move.from_square), center(move.to_square)
        angle = math.atan2(y2 - y1, x2 - x1)
        head = sq * 0.38
        base = (x2 - head * math.cos(angle), y2 - head * math.sin(angle))
        draw.line([(x1, y1), base], fill=color, width=max(4, sq // 8))
        dx, dy = head * 0.6 * math.sin(angle), -head * 0.6 * math.cos(angle)
        draw.polygon([(x2, y2), (base[0] + dx, base[1] + dy), (base[0] - dx, base[1] - dy)], fill=color)

    arrow(ply["uci"], (220, 50, 50, 210))
    if ply.get("best_uci"):
        arrow(ply["best_uci"], (40, 170, 70, 210))
    return _png(Image.alpha_composite(image, overlay).convert("RGB"))
