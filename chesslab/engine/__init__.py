"""ChessLab's built-in engine. Run `python -m chesslab.engine` for a UCI engine."""

from .search import LEVELS, MATE, MAX_LEVEL, Searcher, choose_move, evaluate

__all__ = ["LEVELS", "MATE", "MAX_LEVEL", "Searcher", "choose_move", "evaluate"]
