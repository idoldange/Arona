"""
Arona's playing style, on top of a human-like move source.

600-2600 ELO: Maia-3, run as an external UCI program (like Stockfish; nothing of it
is imported or vendored). Moves are sampled from Maia several times and Arona picks
the sample that suits her, so the choice stays within what players of that ELO do.
Above 2600, or if Maia is unavailable: Stockfish, restyled among near-equal moves.

Maia-3 comes from requirements.txt; the model downloads on first use. To pre-download:
    python -m maia3.cache --model maia3-5m
"""
import asyncio
import math
import random
import sys
import time
from collections import Counter

import chess
import chess.engine

from config import CHESS_ENGINE_MIN_ELO
from console import console

_MATE = 100000
_MAIA_MIN, _MAIA_MAX = 600, 2600
_SAMPLES = 8
_MAIA_CMD = [sys.executable, "-m", "maia3.uci", "--model", "maia3-5m", "--device", "cpu",
             "--no-use-amp", "--use-uci-history", "--multipv", "1"]

_maia = None                 # (transport, engine), kept alive: loading the model is slow
_maia_lock = asyncio.Lock()
_maia_retry_after = 0.0


def style(board: chess.Board, move: chess.Move) -> float:
    """How much this move looks like something Arona would play (-1 .. 1.2)."""
    s = 0.0
    me = board.turn
    piece = board.piece_type_at(move.from_square)
    capture = board.is_capture(move)
    check = board.gives_check(move)
    if capture:
        s += 0.6                                  # sweets! and she is easy to bait
        if piece == chess.QUEEN and board.piece_type_at(move.to_square) == chess.QUEEN:
            s -= 1.3                              # does not want to lose her queen
    if check:
        s += 0.6
    if board.is_castling(move):
        s += 0.6                                  # keep "Sensei" (the king) safe
    elif piece == chess.KING and board.fullmove_number <= 15:
        s -= 0.3
    if piece == chess.KNIGHT:
        s += 0.15
    if len(board.move_stack) >= 2 and board.move_stack[-2].to_square == move.from_square:
        s += 0.3                                  # stubborn: keeps pushing the same piece
    if piece not in (chess.PAWN, chess.KING) and not capture and not check:
        after = board.copy(stack=False)
        after.push(move)
        if after.attackers(not me, move.to_square) and not after.attackers(me, move.to_square):
            s -= 0.5                              # will not abandon a friend
    return max(-1.0, min(1.2, s))


def _pick(moves: list, logits: list) -> chess.Move:
    top = max(logits)
    return random.choices(moves, weights=[math.exp(x - top) for x in logits])[0]


async def warmup():
    """Start Maia and load its model ahead of time so the first move is not slow."""
    global _maia
    async with _maia_lock:
        if _maia is not None:
            return
        try:
            _maia = await chess.engine.popen_uci(_MAIA_CMD + ["--seed", str(random.randrange(2**31))])
            await asyncio.wait_for(
                _maia[1].play(chess.Board(), chess.engine.Limit(nodes=1)), timeout=120
            )
            console.log("Maia-3 ready", "INFO")
        except Exception as e:
            console.log(f"Maia-3 warmup failed, using Stockfish: {type(e).__name__}: {e}", "WARN")
            if _maia is not None:
                _maia[0].close()
                _maia = None


async def shutdown():
    """Stop the Maia process when the bot shuts down."""
    global _maia
    async with _maia_lock:
        if _maia is None:
            return
        try:
            await asyncio.wait_for(_maia[1].quit(), timeout=5)
        except Exception:
            try:
                _maia[0].close()
            except Exception:
                pass
        _maia = None


async def _maia_move(board: chess.Board, elo: int):
    """Return Arona's move from Maia-3, or None if Maia cannot be used."""
    global _maia, _maia_retry_after
    async with _maia_lock:
        if time.monotonic() < _maia_retry_after:
            return None
        try:
            if _maia is None:
                _maia = await chess.engine.popen_uci(_MAIA_CMD + ["--seed", str(random.randrange(2**31))])
            engine = _maia[1]
            temp = 1.0 + max(0, _MAIA_MIN - elo) / 200      # sloppier below Maia's range
            await engine.configure({"Elo": max(_MAIA_MIN, elo), "Temperature": str(temp)})

            async def sample():
                found = Counter()
                for _ in range(_SAMPLES):
                    result = await engine.play(board, chess.engine.Limit(nodes=1))
                    if result.move:
                        found[result.move] += 1
                return found

            found = await asyncio.wait_for(sample(), timeout=40)
        except Exception as e:
            console.log(f"Maia-3 unavailable, using Stockfish: {type(e).__name__}: {e}", "WARN")
            if _maia is not None:
                _maia[0].close()
                _maia = None
            _maia_retry_after = time.monotonic() + 300
            return None
    if not found:
        return None
    # Style matters less the stronger the player is meant to be.
    k = 1.0 - 0.6 * max(0.0, min(1.0, (elo - 1400) / 1200))
    moves = list(found)
    return _pick(moves, [math.log(found[m]) + k * style(board, m) for m in moves])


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


async def choose_move(engine, board: chess.Board, elo: int, think: float):
    """Return Arona's move. `engine` is Stockfish, already configured for `elo`."""
    if elo <= _MAIA_MAX:
        move = await _maia_move(board, elo)
        if move in board.legal_moves:
            return move

    opt = engine.options.get("UCI_Elo")
    floor = getattr(opt, "min", None) or CHESS_ENGINE_MIN_ELO
    budget = max(0.2, min(1.5, think))

    # Below Stockfish's floor: play a sampled (weaker) move more often the lower the ELO.
    if elo < floor:
        deficit = min(1.0, (floor - elo) / max(1, floor - CHESS_ENGINE_MIN_ELO))
        if random.random() < deficit:
            scores = await _scores(engine, board, depth=5, time_limit=budget)
            if scores:
                best = max(scores.values())
                temp = 60 + 240 * deficit        # centipawns
                moves = list(scores)
                return _pick(moves, [(scores[m] - best) / temp + style(board, m) for m in moves])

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
    return _pick(moves, [style(board, m) for m in moves])
