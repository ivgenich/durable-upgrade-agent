"""Whether DDRA_MODEL has a price in the packaged price file. Without one ddra-serve does not start
(pricing/start_check.py). Nothing is called; `--check-key` asks Anthropic (doctor/key_check.py)."""

from ddra.admin.doctor.facts import Facts
from ddra.admin.doctor.result import Line, fail, ok
from ddra.pricing import load_prices
from ddra.pricing.start_check import WHAT_NOW, why_unpriced


def model(f: Facts) -> Line:
    prices = load_prices()
    if why := why_unpriced(f.settings.model, prices):
        return fail("model", f"{why}. ddra-serve does not start with it", WHAT_NOW.format(setting="DDRA_MODEL"))
    fallback = "on" if f.settings.model_fallback else "off"
    return ok("model", f"{f.settings.model} has a price in {prices.version}; model fallback {fallback}")
