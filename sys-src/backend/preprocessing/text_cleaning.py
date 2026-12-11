import re
import unicodedata


# Match fenced blocks, inline code and HTML comments in their original order.
_MARKUP = re.compile(
    r'(?P<fence>^[ \t]{0,3}(?P<marker>`{3,}|~{3,})[^\n]*\n'
    r'.*?(?:^[ \t]{0,3}(?P=marker)[`~]*[ \t]*(?=\n|\Z)|\Z))'
    r'|(?P<inline>(?<!`)(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`))'
    r'|(?P<comment><!--.*?-->)',
    re.MULTILINE | re.DOTALL,
)


def clean_text(text: str | None) -> str:
    """Normalize PR text conservatively without tokenizer-specific processing."""
    if text is None:
        return ""

    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(
        char for char in text
        if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cs"}
    )

    protected = []

    def protect_markup(match: re.Match) -> str:
        if match.group("comment") is not None:
            return " "
        protected.append(match.group())
        # NUL cannot collide with input because control characters were removed.
        return f"\x00{len(protected) - 1}\x00"

    text = _MARKUP.sub(protect_markup, text)
    lines = []
    for line in text.split("\n"):
        if line.startswith(("    ", "\t")) and line.strip():
            lines.append(line)
        elif line.strip():
            # Two trailing spaces can represent a Markdown hard line break.
            lines.append(line.rstrip() + ("  " if line.endswith("  ") else ""))
        else:
            lines.append("")

    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
    if not text.startswith(("    ", "\t")):
        text = text.lstrip()
    text = text.rstrip()
    return re.sub(r"\x00(\d+)\x00", lambda m: protected[int(m.group(1))], text)
