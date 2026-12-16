"""Text that imitates the conversation's framing. Narrow on purpose: ordinary code and prose must come out unchanged.

Replaced by `[role-like text removed]`, matched on the folded copy (`fold`: NFKC, Cyrillic and Greek look-alikes,
invisible characters dropped):
- everywhere, code included: chat-template tokens `<|name|>` (`<|im_start|>`, `<|system|>`), `[INST]`, `[/INST]`,
  `<<SYS>>`, `<</SYS>>`; tool-call tags in lower case: `<function_calls>`, `<function_results>`, `<tool_use>`,
  `<tool_result>` (open or close, with or without a `prefix:`), `<invoke name=...>`, `<parameter name=...>`, their
  close tags, and any `<untrusted...` / `</untrusted...` (any case);
- outside code only: `<system>`, `<assistant>`, `<human>` in lower case, and a `Human:`, `Assistant:` or `System:`
  label at the start of a line (after optional `>`, `*`, `#`, `-`, `_`) followed by text. `User:`, `Tool:` and
  generics such as `Promise<User>` are left alone.
Plain sentences that ask the model to do something are not detected: the checks after the model remain the
defence for those, and so is the tag wrapper around every tool result.
"""

from ddra.release_notes import code_spans, fold, rx

NOTE = "[role-like text removed]"
_NS = r"(?:[a-z]{1,10}:)?"
_ANYWHERE = rx.compile(
    r"<\|[A-Za-z_]{1,20}\|>|\[/?INST\]|<</?SYS>>|"
    rf"</?{_NS}(?:function_calls|function_results|tool_use|tool_result)>|"
    rf"<{_NS}(?:invoke|parameter)\s+name=[^<>\n]{{0,200}}>|</{_NS}(?:invoke|parameter)>|"
    r"(?i:<\s*/?\s*untrusted[A-Za-z0-9_-]{0,80}>?)"
)
_PROSE_TAG = rx.compile(r"</?(?:system|assistant|human)>")
_LABEL = rx.compile(r"(?im)^[ \t>*#_-]{0,12}((?:human|assistant|system)[*_]{0,3}[ \t]*:)[*_]{0,3}[ \t]*\S")


def _replace(_: str) -> str:
    return NOTE


def anywhere(text: str) -> tuple[str, int]:
    """The rules that also apply inside code."""
    return fold.sub(_ANYWHERE, text, _replace)


def prose(text: str) -> tuple[str, int]:
    """The rules for prose only: run it through `code_spans.outside_code`."""
    text, a = fold.sub(_PROSE_TAG, text, _replace)
    text, b = fold.sub(_LABEL, text, lambda _: f"{NOTE}:", group=1)
    return text, a + b


def neutralize(text: str) -> tuple[str, int]:
    text, a = anywhere(text)
    text, b = code_spans.outside_code(text, prose)
    return text, a + b
