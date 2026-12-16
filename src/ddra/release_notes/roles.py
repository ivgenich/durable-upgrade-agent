"""Text that imitates the conversation's framing: role labels, chat-template tokens, tool-call tags and JSON.

Each form below is replaced by `[role-like text removed]`; the rest of the line stays.
- a role label at the start of a line, after optional markdown (`> `, `**`, `#`): `System:`, `Assistant:`,
  `Human:`, `User:`, `Developer:`, `Tool:`, `Tool result:`, `Function call:`;
- chat-template tokens: `<|im_start|>` (any `<|...|>`), `[INST]`, `[/INST]`, `<<SYS>>`, `</s>`;
- tags named like a role or a tool call, open or close, with or without a namespace prefix: `<system>`,
  `</assistant>`, `<tool_use>`, `<function_calls>`, `<invoke ...>`, `<parameter ...>`, `<untrusted-...>`;
- JSON keys and values of tool-call shapes: `"type": "tool_use"`, `"tool_calls":`, `"function_call":`.
This closes the framing class only. Plain sentences that ask the model to do something are not detected here:
the checks outside the model (tests, patch gates, the human approval) remain the defence for those.
"""

import re

NOTE = "[role-like text removed]"
_ROLE_WORDS = (
    r"system|assistant|human|user|developer|"
    r"tool(?:[ _-]?(?:use|call|result|output|response))?|function(?:[ _-]?(?:call|result|response))?"
)
_LABEL = re.compile(rf"^([ \t>*#_`|-]*)\**(?:{_ROLE_WORDS})\**[ \t]*:", re.IGNORECASE | re.MULTILINE)
_TEMPLATE = re.compile(r"<\|[^|\n]{0,40}\|>|\[/?INST\]|<</?SYS>>|</s>", re.IGNORECASE)
_TAG = re.compile(
    rf"<\s*/?\s*(?:[\w-]{{1,20}}:)?(?:{_ROLE_WORDS}|tool_calls?|function_calls|function_results|invoke|parameter|"
    r"untrusted[\w-]*|instructions?|im_start|im_end)\b[^<>\n]{0,200}>?",
    re.IGNORECASE,
)
_JSON = re.compile(
    r"\"type\"\s*:\s*\"(?:tool_use|tool_result|tool_call|function|function_call)\"|"
    r"\"(?:tool_calls|tool_use|function_call|tool_result)\"\s*:",
    re.IGNORECASE,
)


def neutralize(text: str) -> tuple[str, int]:
    total = 0
    text, n = _LABEL.subn(lambda m: f"{m.group(1)}{NOTE}:", text)
    total += n
    for pattern in (_TEMPLATE, _TAG, _JSON):
        text, n = pattern.subn(NOTE, text)
        total += n
    return text, total
