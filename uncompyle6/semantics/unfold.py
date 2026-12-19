"""Print constants that Python 2's peephole optimizer folded as the expressions
they were folded from.

CPython 2's optimizer folds ``10 ** 6``, ``1 << 64``, ``-(1)`` and the like into
one constant, which it *appends* to ``co_consts``; the operands stay in
``co_consts``, now unused. Printing the folded value as a literal therefore
compiles to a different constant table: the value takes its place in source
order instead of at the end, and every constant after it moves.

The leftovers make the folds recoverable. Apart from slot 0 of a function
(its docstring or None), nothing else leaves a constant unused, so a
constant at the end of the table that is ``a OP b`` (or ``OP a``) of unused
constants ``a``, ``b`` before it is a fold. The folds are appended in code
order, so the run of such constants at the end of the table, whose first uses
in the code come in the same order as their indices, are the folded ones.
Which operator produced the value does not matter to the bytecode (it is
folded away); the operands' place in the table does.
"""

import operator

from uncompyle6.util import better_repr

LOAD_CONST = 100
HAVE_ARGUMENT = 90
CO_OPTIMIZED = 0x1

# Tried in this order; the first that reproduces the value is printed.
BINARY = (
    ("**", operator.pow),
    ("*", operator.mul),
    ("<<", operator.lshift),
    ("+", operator.add),
    ("-", operator.sub),
    ("/", operator.truediv),
    ("//", operator.floordiv),
    ("%", operator.mod),
    (">>", operator.rshift),
    ("&", operator.and_),
    ("|", operator.or_),
    ("^", operator.xor),
)
UNARY = (("-", operator.neg), ("~", operator.invert))
NUMBER = (int, float, complex)


class FoldedConst:
    """Stands in for a LOAD_CONST's value: the source text to print for it.

    parts is that text in pieces, each (is_operand, text): the operands are
    where the expression can be broken over lines.
    """

    def __init__(self, text: str, parts=None):
        self.text = text
        self.parts = parts or [(True, text)]

    def __repr__(self):
        return self.text


def _same(a, b) -> bool:
    # Python 2 int and long (xdis's LongTypeForPython3, an int subclass) are one
    # family here: a fold that overflows the compiling platform's int gives a
    # long (CCP compiles on Windows, where int is 32-bit).
    if isinstance(a, int) and isinstance(b, int):
        return int(a) == int(b)
    return type(a) is type(b) and (a == b or (a != a and b != b))


def _apply(fn, *args):
    try:
        if fn in (operator.pow, operator.lshift) and abs(args[-1]) > 4096:
            return None
        return fn(*args)
    except Exception:
        return None


def folded_constants(code, version) -> dict:
    """{index in co_consts: source text} for the constants the optimizer folded."""
    consts = code.co_consts
    raw = bytearray(code.co_code)
    first_use, i = {}, 0
    while i < len(raw):
        op = raw[i]
        if op >= HAVE_ARGUMENT:
            if op == LOAD_CONST:
                first_use.setdefault(raw[i + 1] | (raw[i + 2] << 8), i)
            i += 3
        else:
            i += 1
    reserved = {0} if code.co_flags & CO_OPTIMIZED else set()
    unused = [
        k for k in range(len(consts))
        if k not in first_use and k not in reserved and isinstance(consts[k], NUMBER)
    ]

    memo = {}

    def explain(k):
        if k not in memo:
            memo[k] = _explain(k)
        return memo[k]

    def first_leaf(j):
        """The co_consts index of the leftmost literal j's text starts with:
        j itself, or, for an unused constant that is a fold of others (an
        intermediate of a chained fold), its left operand's."""
        if j in unused:
            how = explain(j)
            if how is not None:
                return first_leaf(how[1])
        return j

    def _explain(k):
        value = consts[k]
        if not isinstance(value, NUMBER):
            return None
        pool = [j for j in unused if j < k]
        for sym, fn in UNARY:
            for a in pool:
                if _same(_apply(fn, consts[a]), value):
                    return (sym, a)
        # One operand may be a constant the code also uses elsewhere (folding
        # appends the result whatever its operands); the other, left unused,
        # is what shows there was a fold. Of the operand orders that give the
        # value, the one whose literals come in table order: compiling adds
        # constants in source order.
        numbers = [j for j in range(k) if j not in reserved and isinstance(consts[j], NUMBER)]
        for operands in (pool, numbers):
            for sym, fn in BINARY:
                found = [
                    (a, b) for a in operands for b in operands
                    if (a in pool or b in pool)
                    and _same(_apply(fn, consts[a], consts[b]), value)
                ]
                if found:
                    a, b = min(found, key=lambda ab: (first_leaf(ab[0]) > first_leaf(ab[1]), ab))
                    return (sym, a, b)
        return None

    # The folded run: from the end of the table backwards, while each constant is
    # explainable, and the referenced ones are first used in index order.
    tail, k = {}, len(consts) - 1
    last_use = None
    while k >= 0 and (k in first_use or k in unused):
        if isinstance(consts[k], tuple) and k in first_use:
            # A folded tuple: printing the tuple reproduces the fold, so it needs
            # no text, but it is part of the appended run.
            how = None
        else:
            how = explain(k)
            if how is None:
                break
        if k in first_use:
            if last_use is not None and first_use[k] > last_use:
                break
            last_use = first_use[k]
        if how is not None:
            tail[k] = how
        k -= 1

    def parts(k, top=True):
        if k not in tail:
            return [(True, better_repr(consts[k], version))]
        how = tail[k]
        if len(how) == 2:
            inner = [(False, how[0] + "(")] + parts(how[1], False) + [(False, ")")]
        else:
            inner = parts(how[1], False) + [(False, " %s " % how[0])] + parts(how[2], False)
        return inner if top else [(False, "(")] + inner + [(False, ")")]

    return {k: parts(k) for k in tail if k in first_use}


def annotate_folded(tokens, code, version) -> None:
    """Swap the value of each LOAD_CONST of a folded constant for its expression."""
    if version >= (3, 0) or not hasattr(code, "co_code"):
        return
    folded = folded_constants(code, version)
    if not folded:
        return
    for t in tokens:
        if t.kind == "LOAD_CONST" and t.attr in folded:
            pieces = folded[t.attr]
            t.pattr = FoldedConst("".join(x for _, x in pieces), pieces)
