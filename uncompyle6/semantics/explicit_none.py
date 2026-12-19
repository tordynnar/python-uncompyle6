#  Copyright (c) 2026 by the eve-fidelity fork's authors
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
"""Which "return None" the Python 2.7 source spelled out.

"return" and "return None" compile to the same LOAD_CONST None; RETURN_VALUE,
but the name None in source is first compiled as a name (the peephole
optimizer then turns the load into LOAD_CONST None), so it enters co_names, in
order of first use like every name. "return" adds nothing.

So 'None' in co_names says the source wrote None somewhere, and its position
says where first: after the first use of the name before it in co_names and
before the first use of the name after it. Only that first use shows in the
bytecode; any later None could be written either way. If the first
LOAD_CONST None in that window is a return's, that return said "return None".
"""

from xdis import get_opcode

# opcodes whose argument indexes co_names, in Python 2.7
_NAME_OPS = frozenset(
    ("STORE_NAME", "DELETE_NAME", "STORE_ATTR", "DELETE_ATTR", "STORE_GLOBAL",
     "DELETE_GLOBAL", "LOAD_NAME", "LOAD_ATTR", "IMPORT_NAME", "IMPORT_FROM",
     "LOAD_GLOBAL")
)


def first_explicit_none(code, version, is_pypy=False):
    """The offset of the LOAD_CONST None that is the source's first written
    None, if it can be told; else None."""
    if tuple(version[:2]) != (2, 7) or "None" not in code.co_names:
        return None
    try:
        none_const = code.co_consts.index(None)
    except ValueError:
        return None
    opc = get_opcode(version, is_pypy)
    co = code.co_code
    if isinstance(co, str):
        co = co.encode("latin-1")
    first_use = {}
    none_loads = []
    i, n = 0, len(co)
    handlers = set()
    while i < n:
        op = co[i]
        name = opc.opname[op]
        if op >= opc.HAVE_ARGUMENT:
            arg = co[i + 1] | (co[i + 2] << 8)
            if name in _NAME_OPS:
                first_use.setdefault(arg, i)
            elif name == "LOAD_CONST" and arg == none_const:
                none_loads.append(i)
            elif name in ("SETUP_FINALLY", "SETUP_WITH"):
                handlers.add(i + 3 + arg)
            i += 3
        else:
            i += 1
    # a try/finally's or with's own None, right before its handler
    none_loads = [o for o in none_loads if o + 3 not in handlers]
    if code.co_flags & 0x20:
        # a generator's return takes no value: its None was never written
        ret = opc.opmap["RETURN_VALUE"]
        none_loads = [o for o in none_loads if o + 3 >= n or co[o + 3] != ret]
    k = code.co_names.index("None")
    before = [first_use[j] for j in range(k) if j in first_use]
    after = [first_use[j] for j in range(k + 1, len(code.co_names)) if j in first_use]
    lo = max(before) if before else -1
    hi = min(after) if after else n
    window = [o for o in none_loads if lo < o < hi]
    return window[0] if window else None


def return_offset(node):
    """The offset of the LOAD_CONST of a return-None node, if found."""
    while not hasattr(node, "offset") and len(node):
        node = node[0]
    return getattr(node, "offset", None)
