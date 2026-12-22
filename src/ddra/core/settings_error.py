"""One line for settings that cannot be read, for the command-line tools: which setting and why, never its value
(a value may be a secret)."""

from pydantic import ValidationError

from ddra.core.config import Settings


def env_name(field: str) -> str:
    """The environment variable for a Settings field: DDRA_<FIELD>, or the field's own alias."""
    info = Settings.model_fields.get(field)
    alias = getattr(info.validation_alias, "choices", None) if info else None
    if alias:
        return str(alias[0])
    return field if field.isupper() else f"DDRA_{field.upper()}"


def line(exc: ValidationError) -> str:
    """For example `DDRA_BUDGET_USD_PER_DAY: Input should be greater than 0`."""
    parts = []
    for error in exc.errors(include_url=False, include_input=False):
        where = env_name(str(error["loc"][0])) if error["loc"] else "settings"
        message = error["msg"].removeprefix(f"Value error, {where}: ")  # our own checks may name the setting too
        parts.append(f"{where}: {message}")
    return "; ".join(parts)
