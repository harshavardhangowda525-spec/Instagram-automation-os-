"""Generation provider adapters. Each exposes the same interface (see base.Provider)."""
from .higgsfield import HiggsfieldProvider
from .local import LocalFounderEditProvider

PROVIDERS = [LocalFounderEditProvider(), HiggsfieldProvider()]
