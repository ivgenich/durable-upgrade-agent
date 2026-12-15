"""The reason codes and the finding record live in core.reasons, so the ecosystem layer can name a reason without
importing the gates (R4-15). Every gate imports them from here, as before."""

from ddra.core.reasons import Finding, Reason

__all__ = ["Finding", "Reason"]
