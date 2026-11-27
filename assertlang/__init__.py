"""断言语言（assertlang）。

它不属于 `eel`，也不属于 `eel.evalkit`——两边都依赖它，谁都不拥有它。
这样"什么算成立"只有一份实现，同时评价器仍然不依赖被评价对象。

```python
from assertlang import parse, evaluate, validate

expr = parse({"all": ["tests == pass", "build == fixed"]})
evaluate(expr, {"tests": "pass", "build": "fixed"}).ok   # True
validate(expr, known_handles=["tests", "build"])          # []
```
"""

from .core import (
    ARTIFACT,
    BINARY_OPS,
    METRIC,
    OPS,
    RESERVED,
    STATE,
    UNARY_OPS,
    All,
    Any_,
    AssertionSyntaxError,
    Atom,
    Failure,
    Not,
    Verdict,
    describe,
    evaluate,
    format_value,
    handles_in,
    parse,
    parse_atom,
    parse_literal,
    validate,
)

__all__ = [
    "ARTIFACT", "BINARY_OPS", "METRIC", "OPS", "RESERVED", "STATE", "UNARY_OPS",
    "All", "Any_", "AssertionSyntaxError", "Atom", "Failure", "Not", "Verdict",
    "describe", "evaluate", "format_value", "handles_in", "parse", "parse_atom",
    "parse_literal", "validate",
]
