"""Append-only expansion: twenty-one exercises for incident assessment, reliability, and distributed systems."""
from .distributed import PROBLEMS as DISTRIBUTED_PROBLEMS
from .reliability import PROBLEMS as RELIABILITY_PROBLEMS

FIFTH_WAVE = [*RELIABILITY_PROBLEMS, *DISTRIBUTED_PROBLEMS]
