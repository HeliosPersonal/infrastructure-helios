"""Minimal template renderer for the Alloy fan-out templates.

Rules:
- ``${name}`` is replaced by the value supplied for ``name``.
- ``$${`` renders as a literal ``${`` and is never a placeholder.
- A placeholder with no supplied value raises KeyError.
- A supplied variable the template does not use raises ValueError.
- Inserted values are not rendered again.
"""
import re

_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_ESCAPE_TOKEN = "\x00TFTPL_LITERAL_DOLLAR_BRACE\x00"


def render(path, variables):
    with open(path, "r") as fh:
        text = fh.read()
    escaped = text.replace("$${", _ESCAPE_TOKEN)
    used = set(_PLACEHOLDER.findall(escaped))

    unused = sorted(set(variables) - used)
    if unused:
        raise ValueError("variables not used by %s: %s" % (path, ", ".join(unused)))

    def _substitute(match):
        name = match.group(1)
        if name not in variables:
            raise KeyError(name)
        return str(variables[name])

    rendered = _PLACEHOLDER.sub(_substitute, escaped)
    return rendered.replace(_ESCAPE_TOKEN, "${")
