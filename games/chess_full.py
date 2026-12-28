"""Arona at full power: ONE Stockfish kept alive, so it remembers its search and ponders.

Pondering = it keeps thinking during the player's turn. If the player makes the expected move,
python-chess sends `ponderhit` on the next play() and the reply is almost instant.
It is stopped after CHESS_PONDER_MAX_SECONDS so an abandoned game doesn't burn CPU forever.
"""
import asyncio
import os

import chess
import chess.engine

from config import (CHESS_FULL_POWER_DYNAMIC, CHESS_FULL_POWER_HASH_MB, CHESS_FULL_POWER_THREADS,
                    CHESS_PONDER, CHESS_PONDER_MAX_SECONDS)
from console import console

_CLOCK_FACTOR = 2.0  # pretend clock = cap x this, for 10 moves
_engine = None
_lock = asyncio.Lock()  # shared by every channel: only one full-power search at a time
_idle: "asyncio.Task | None" = None


async def _start(path: str):
    _, engine = await chess.engine.popen_uci(path)
    wanted = {"Threads": max(1, min(CHESS_FULL_POWER_THREADS, os.cpu_count() or 1)),
              "Hash": CHESS_FULL_POWER_HASH_MB, "UCI_LimitStrength": False}
    # set once here only: configure() while pondering would throw the ponder away
    await engine.configure({k: v for k, v in wanted.items() if k in engine.options})
    return engine


async def _quit():
    global _engine
    engine, _engine = _engine, None
    if engine is not None:
        try:
            await asyncio.wait_for(engine.quit(), timeout=5)
        except Exception as e:
            console.log(f"[Chess] full-power engine did not quit cleanly: {e}", "WARN")


async def _quit_when_idle():
    await asyncio.sleep(CHESS_PONDER_MAX_SECONDS)
    async with _lock:
        await _quit()


def _cancel_idle():
    if _idle is not None:
        _idle.cancel()


def _limit(seconds: float) -> chess.engine.Limit:
    """`seconds` is always the hard cap. Dynamic adds a pretend clock so Stockfish can stop sooner."""
    if not CHESS_FULL_POWER_DYNAMIC:
        return chess.engine.Limit(time=seconds)
    clock = seconds * _CLOCK_FACTOR
    return chess.engine.Limit(time=seconds, white_clock=clock, black_clock=clock, remaining_moves=10)


async def play(path: str, board: chess.Board, seconds: float, game) -> "chess.Move | None":
    global _engine, _idle
    async with _lock:
        _cancel_idle()
        for attempt in (1, 2):
            try:
                if _engine is None:
                    _engine = await _start(path)
                result = await _engine.play(board.copy(), _limit(seconds),
                                            game=game, ponder=CHESS_PONDER)
                break
            except chess.engine.EngineError as e:
                console.log(f"[Chess] full-power engine failed: {e}", "WARN")
                await _quit()
                if attempt == 2:
                    raise
        _idle = asyncio.create_task(_quit_when_idle())
        return result.move


async def shutdown():
    _cancel_idle()
    async with _lock:
        await _quit()
