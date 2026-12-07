"""ChessLab's built-in engine. Run `python -m chesslab.engine` for a UCI engine."""

from .search import LEVELS, MATE, Searcher, choose_move, evaluate

__all__ = ["LEVELS", "MATE", "Searcher", "choose_move", "evaluate"]
