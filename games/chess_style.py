"""
Arona's playing style: naive (grabs pieces, loves giving check, brings the queen
out early, forgets to castle) while keeping the strength the user asked for.

The engine first picks its move at the requested ELO; style only swaps it for
another move of about the same evaluation. Below the engine's own minimum ELO
(Stockfish: 1320) weaker moves are mixed in, since UCI_Elo cannot go that low.
"""
import math
import random

import chess
import chess.engine

from config import CHESS_ENGINE_MIN_ELO

_MATE = 100000


def _bonus(board: chess.Board, move: chess.Move) -> int:
    """How much this move looks like something Arona would play."""
    b = 0
    if board.is_capture(move):
        b += 35                      # ooh, a free snack
    if board.gives_check(move):
        b += 45
    if move.promotion:
        b += 20
    piece = board.piece_type_at(move.from_square)
    if piece == chess.QUEEN and board.fullmove_number <= 10:
        b += 30
    if piece == chess.KNIGHT:
        b += 10                      # jumpy horse is fun
    if board.is_castling(move):
        b -= 15
    return b


async def _scores(engine, board, depth: int, time_limit: float) -> dict:
    """Full-strength evaluation of every legal move, from the side to move."""
    infos = await engine.analyse(
        board,
        chess.engine.Limit(depth=depth, time=time_limit),
        multipv=board.legal_moves.count(),
        options={"UCI_LimitStrength": False} if "UCI_LimitStrength" in engine.options else {},
    )
    return {
        i["pv"][0]: i["score"].relative.score(mate_score=_MATE)
        for i in infos if i.get("pv") and "score" in i
    }


def _pick(board, moves: list, logits: list) -> chess.Move:
    top = max(logits)
    return random.choices(moves, weights=[math.exp(x - top) for x in logits])[0]


async def choose_move(engine, board: chess.Board, elo: int, think: float):
    """Return Arona's move. `engine` must already be configured for `elo`."""
    opt = engine.options.get("UCI_Elo")
    floor = getattr(opt, "min", None) or CHESS_ENGINE_MIN_ELO
    budget = max(0.2, min(1.5, think))

    # Below the engine's floor: play a sampled (weaker) move more often the lower the ELO.
    if elo < floor:
        deficit = min(1.0, (floor - elo) / max(1, floor - CHESS_ENGINE_MIN_ELO))
        if random.random() < deficit:
            scores = await _scores(engine, board, depth=5, time_limit=budget)
            if scores:
                best = max(scores.values())
                temp = 60 + 240 * deficit        # centipawns
                moves = list(scores)
                return _pick(board, moves, [(scores[m] - best) / temp + _bonus(board, m) / 60 for m in moves])

    base = (await engine.play(board, chess.engine.Limit(time=think))).move
    if base is None or board.legal_moves.count() < 2:
        return base

    scores = await _scores(engine, board, depth=10, time_limit=budget)
    ref = scores.get(base)
    if ref is None or abs(ref) > _MATE - 1000:   # never play around with forced mates
        return base

    # Narrower window at high ELO, where 40 centipawns already matters.
    window = max(10, min(40, (3190 - elo) / 30))
    moves = [m for m, s in scores.items() if abs(s - ref) <= window]
    if not moves:
        return base
    return _pick(board, moves, [_bonus(board, m) / 25 for m in moves])
