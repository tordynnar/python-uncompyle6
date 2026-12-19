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

import math
import operator

from uncompyle6.util import better_repr

LOAD_CONST = 100
HAVE_ARGUMENT = 90
CO_OPTIMIZED = 0x1
BUILD_TUPLE = 102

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
# uncompyle6's PRECEDENCE values (consts.py): lower binds tighter
PREC = {"**": 4, "*": 8, "/": 8, "//": 8, "%": 8, "+": 10, "-": 10,
        "<<": 12, ">>": 12, "&": 14, "^": 16, "|": 18}
PREC_UNARY = 6
NUMBER = (int, float, complex)
# What the optimizer folds: numbers, and sequences (tuples, strings) whose
# result has at most 20 items.
FOLDABLE = NUMBER + (tuple, str, bytes)


class FoldedConst:
    """Stands in for a LOAD_CONST's value: the source text to print for it.

    parts is that text in pieces, each (is_operand, text): the operands are
    where the expression can be broken over lines.
    """

    def __init__(self, text: str, parts=None, prec=None):
        self.text = text
        self.parts = parts or [(True, text)]
        # uncompyle6's PRECEDENCE of its top operator (lower binds tighter)
        self.prec = prec

    def __repr__(self):
        return self.text


class _Unicode(str):
    """A Python 2 unicode constant's text (xdis gives a UnicodeForPython3,
    whose str value is not the text): folding keeps the type, as Python 2's
    unicode operations do."""

    def __add__(self, other):
        return _Unicode(str.__add__(self, other)) if isinstance(other, str) else NotImplemented

    def __radd__(self, other):
        return _Unicode(str.__add__(other, self)) if isinstance(other, str) else NotImplemented

    def __mul__(self, n):
        return _Unicode(str.__mul__(self, n))

    __rmul__ = __mul__

    def __mod__(self, args):
        return _Unicode(str.__mod__(self, args))

    def __rmod__(self, fmt):
        # str % unicode is unicode
        return _Unicode(str.__mod__(fmt, self)) if isinstance(fmt, str) else NotImplemented


def _as_value(c):
    try:
        from xdis.cross_types import UnicodeForPython3
    except ImportError:  # pragma: no cover
        return c
    if isinstance(c, UnicodeForPython3):
        try:
            return _Unicode(c.value.decode("utf-8"))
        except (AttributeError, UnicodeDecodeError):
            return c
    return c


def _is_long(v) -> bool:
    """Whether v is a Python 2 long (xdis's LongTypeForPython3)."""
    return isinstance(v, int) and type(v).__name__ == "LongTypeForPython3"


def _same(a, b) -> bool:
    # Python 2 int and long (xdis's LongTypeForPython3, an int subclass) are one
    # family here: a fold that overflows the compiling platform's int gives a
    # long (CCP compiles on Windows, where int is 32-bit).
    if isinstance(a, int) and isinstance(b, int):
        return int(a) == int(b)
    if isinstance(a, float) and isinstance(b, float) and a == b == 0:
        # the compiler keeps 0.0 and -0.0 apart
        return math.copysign(1, a) == math.copysign(1, b)
    return type(a) is type(b) and (a == b or (a != a and b != b))


def _int_kind_fits(args, value) -> bool:
    """For ints: whether Python 2 (32-bit) gives value's kind, int or long,
    for an operation on args: a long if any operand is, or on overflow."""
    if not (isinstance(value, int) and all(isinstance(a, int) for a in args)):
        return True
    if any(type(a) is bool for a in args + (value,)):
        return True
    any_long = any(_is_long(a) for a in args)
    if _is_long(value):
        return any_long or not -(2 ** 31) <= int(value) < 2 ** 31
    # an int: no long operand (a 64-bit build keeps big results ints)
    return not any_long


def _types_fit(sym, a, b, value) -> bool:
    """Whether a sym b could give value, by type alone."""
    if isinstance(value, NUMBER):
        return isinstance(a, NUMBER) and isinstance(b, NUMBER)
    if sym == "*":
        return (isinstance(a, int) and type(b) is type(value)) or (
            isinstance(b, int) and type(a) is type(value)
        )
    if sym == "+":
        if type(value) is _Unicode:
            # str + unicode is unicode in Python 2
            return isinstance(a, str) and isinstance(b, str) and _Unicode in (type(a), type(b))
        return type(a) is type(value) and type(b) is type(value)
    if sym == "%":
        if type(value) is _Unicode and isinstance(a, str):
            # a str format with a unicode argument gives unicode
            items = b if isinstance(b, tuple) else (b,)
            return type(a) is _Unicode or any(type(x) is _Unicode for x in items)
        return type(a) is type(value)
    return False


def _apply(fn, *args):
    try:
        if any(isinstance(a, (tuple, str, bytes)) for a in args):
            # sequences: the optimizer keeps no result over 20 items
            if fn is operator.mul and any(
                isinstance(a, int) and not 0 <= a <= 20 for a in args
            ):
                return None
            result = fn(*args)
            if (
                fn is operator.mod and type(result) is str and isinstance(args[1], tuple)
                and any(type(x) is _Unicode for x in args[1])
            ):
                result = _Unicode(result)  # str % (unicode, ...) is unicode
            return result if len(result) <= 20 else None
        if fn in (operator.pow, operator.lshift) and abs(args[-1]) > 4096:
            return None
        return fn(*args)
    except Exception:
        return None


# Python 2.7's compile.c opcode_stack_effect, by name (oparg-dependent ones
# in _effect)
_EFFECT_27 = {
    "POP_TOP": -1, "ROT_TWO": 0, "ROT_THREE": 0, "DUP_TOP": 1, "ROT_FOUR": 0,
    "UNARY_POSITIVE": 0, "UNARY_NEGATIVE": 0, "UNARY_NOT": 0, "UNARY_CONVERT": 0,
    "UNARY_INVERT": 0, "SET_ADD": -1, "LIST_APPEND": -1, "MAP_ADD": -2,
    "BINARY_POWER": -1, "BINARY_MULTIPLY": -1, "BINARY_DIVIDE": -1,
    "BINARY_MODULO": -1, "BINARY_ADD": -1, "BINARY_SUBTRACT": -1,
    "BINARY_SUBSCR": -1, "BINARY_FLOOR_DIVIDE": -1, "BINARY_TRUE_DIVIDE": -1,
    "INPLACE_FLOOR_DIVIDE": -1, "INPLACE_TRUE_DIVIDE": -1,
    "SLICE+0": 0, "SLICE+1": -1, "SLICE+2": -1, "SLICE+3": -2,
    "STORE_SLICE+0": -2, "STORE_SLICE+1": -3, "STORE_SLICE+2": -3, "STORE_SLICE+3": -4,
    "DELETE_SLICE+0": -1, "DELETE_SLICE+1": -2, "DELETE_SLICE+2": -2, "DELETE_SLICE+3": -3,
    "INPLACE_ADD": -1, "INPLACE_SUBTRACT": -1, "INPLACE_MULTIPLY": -1,
    "INPLACE_DIVIDE": -1, "INPLACE_MODULO": -1, "STORE_SUBSCR": -3, "STORE_MAP": -2,
    "DELETE_SUBSCR": -2, "BINARY_LSHIFT": -1, "BINARY_RSHIFT": -1, "BINARY_AND": -1,
    "BINARY_XOR": -1, "BINARY_OR": -1, "INPLACE_POWER": -1, "GET_ITER": 0,
    "PRINT_EXPR": -1, "PRINT_ITEM": -1, "PRINT_NEWLINE": 0, "PRINT_ITEM_TO": -2,
    "PRINT_NEWLINE_TO": -1, "INPLACE_LSHIFT": -1, "INPLACE_RSHIFT": -1,
    "INPLACE_AND": -1, "INPLACE_XOR": -1, "INPLACE_OR": -1, "BREAK_LOOP": 0,
    "SETUP_WITH": 4, "WITH_CLEANUP": -1, "LOAD_LOCALS": 1, "RETURN_VALUE": -1,
    "IMPORT_STAR": -1, "EXEC_STMT": -3, "YIELD_VALUE": 0, "POP_BLOCK": 0,
    "END_FINALLY": -3, "BUILD_CLASS": -2, "STORE_NAME": -1, "DELETE_NAME": 0,
    "FOR_ITER": 1, "STORE_ATTR": -2, "DELETE_ATTR": -1, "STORE_GLOBAL": -1,
    "DELETE_GLOBAL": 0, "LOAD_CONST": 1, "LOAD_NAME": 1, "BUILD_MAP": 1,
    "LOAD_ATTR": 0, "COMPARE_OP": -1, "IMPORT_NAME": -1, "IMPORT_FROM": 1,
    "JUMP_FORWARD": 0, "JUMP_IF_TRUE_OR_POP": 0, "JUMP_IF_FALSE_OR_POP": 0,
    "JUMP_ABSOLUTE": 0, "POP_JUMP_IF_FALSE": -1, "POP_JUMP_IF_TRUE": -1,
    "LOAD_GLOBAL": 1, "CONTINUE_LOOP": 0, "SETUP_LOOP": 0, "SETUP_EXCEPT": 0,
    "SETUP_FINALLY": 0, "LOAD_FAST": 1, "STORE_FAST": -1, "DELETE_FAST": 0,
    "LOAD_CLOSURE": 1, "LOAD_DEREF": 1, "STORE_DEREF": -1, "NOP": 0,
}


def _effect(name, arg):
    if arg is None:
        return _EFFECT_27[name]
    nargs = arg % 256 + 2 * (arg // 256)
    if name == "UNPACK_SEQUENCE":
        return arg - 1
    if name == "DUP_TOPX":
        return arg
    if name in ("BUILD_TUPLE", "BUILD_LIST", "BUILD_SET"):
        return 1 - arg
    if name == "RAISE_VARARGS":
        return -arg
    if name == "CALL_FUNCTION":
        return -nargs
    if name in ("CALL_FUNCTION_VAR", "CALL_FUNCTION_KW"):
        return -nargs - 1
    if name == "CALL_FUNCTION_VAR_KW":
        return -nargs - 2
    if name == "MAKE_FUNCTION":
        return -arg
    if name == "BUILD_SLICE":
        return -2 if arg == 3 else -1
    if name == "MAKE_CLOSURE":
        return -arg - 1
    return _EFFECT_27[name]


def stack_depth(code, sites=None):
    """The stack size 2.7's compiler would give code as it is now, with each
    folded tuple constant counted as the items it was built from, as before
    the optimizer folded it (compile.c's stackdepth). Less than co_stacksize:
    the optimizer folded operations too. None if it cannot tell.
    sites: filled with, per constant, the most on the stack where it is loaded."""
    from xdis.opcodes import opcode_27 as op

    raw = bytes(code.co_code)
    names = op.opname
    jrel, jabs = set(op.hasjrel), set(op.hasjabs)
    consts = code.co_consts
    ins, i, ext = [], 0, 0
    while i < len(raw):
        o = raw[i]
        if o >= HAVE_ARGUMENT:
            arg = raw[i + 1] | (raw[i + 2] << 8) | ext
            ext = 0
            if names[o] == "EXTENDED_ARG":
                ext = arg << 16
                i += 3
                continue
            ins.append((i, names[o], arg, i + 3 + arg if o in jrel else arg if o in jabs else None))
            i += 3
        else:
            ins.append((i, names[o], None, None))
            i += 1
    at = {off: n for n, (off, _, _, _) in enumerate(ins)}

    def built(c):
        # the most a constant needed while built from its items
        if isinstance(c, tuple) and c:
            return max(n + built(x) for n, x in enumerate(c))
        return 1

    peaks = []
    for n, (off, name, arg, _) in enumerate(ins):
        if name == "LOAD_CONST":
            c = consts[arg]
            # (a from-import's names: the compiler's own tuple)
            imported = n + 1 < len(ins) and ins[n + 1][1] == "IMPORT_NAME"
            peaks.append(built(c) if isinstance(c, tuple) and not imported else 1)
        else:
            peaks.append(None)
    starts = {0} | {t for (_, _, _, t) in ins if t is not None}
    startdepth = {}
    seen = set()
    best = [0]
    import sys

    def walk(n, depth):
        # one block: from n to the next block start
        off = ins[n][0]
        if off in seen or startdepth.get(off, -1) >= depth:
            return
        seen.add(off)
        startdepth[off] = depth
        m = n
        try:
            while m < len(ins):
                off2, name, arg, target = ins[m]
                if m > n and off2 in starts:
                    walk(m, depth)
                    return
                if peaks[m] is not None:
                    best[0] = max(best[0], depth + peaks[m])
                    if sites is not None:
                        sites[arg] = max(sites.get(arg, 0), depth)
                depth += _effect(name, arg)
                best[0] = max(best[0], depth)
                if target is not None and target in at:
                    target_depth = depth
                    if name == "FOR_ITER":
                        target_depth = depth - 2
                    elif name in ("SETUP_FINALLY", "SETUP_EXCEPT"):
                        target_depth = depth + 3
                        best[0] = max(best[0], target_depth)
                    elif name in ("JUMP_IF_TRUE_OR_POP", "JUMP_IF_FALSE_OR_POP"):
                        depth -= 1
                    walk(at[target], target_depth)
                    if name in ("JUMP_ABSOLUTE", "JUMP_FORWARD"):
                        return
                m += 1
        finally:
            seen.discard(off)

    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 20000))
    try:
        walk(0, 0)
    except (KeyError, IndexError, RecursionError):
        return None
    finally:
        sys.setrecursionlimit(limit)
    return best[0]


def folded_constants(code, version) -> dict:
    """{index in co_consts: source text} for the constants the optimizer folded."""
    shown = code.co_consts  # for the text
    consts = tuple(_as_value(c) for c in code.co_consts)
    raw = bytearray(code.co_code)
    first_use, i = {}, 0
    # A tuple of constants the optimizer did not fold has a fold among its
    # items past the first (after one, it counts constants afresh)
    in_unfolded_tuple = set()
    run = []
    while i < len(raw):
        op = raw[i]
        if op >= HAVE_ARGUMENT:
            arg = raw[i + 1] | (raw[i + 2] << 8)
            if op == LOAD_CONST:
                first_use.setdefault(arg, i)
                run.append(arg)
            else:
                if op == BUILD_TUPLE and 2 <= arg <= len(run):
                    in_unfolded_tuple.update(run[len(run) - arg + 1:])
                run = []
            i += 3
        else:
            run = []
            i += 1
    # a function's docstring slot (a lambda's None); comprehensions have none
    reserved = (
        {0}
        if code.co_flags & CO_OPTIMIZED
        and code.co_name not in ("<genexpr>", "<setcomp>", "<dictcomp>")
        else set()
    )
    # The items of a folded tuple stay in the table unused, accounted for by
    # the tuple: not leftovers of an operation.
    tuple_items = set()
    index_of = {}
    for j, c in enumerate(consts):
        try:
            index_of.setdefault((type(c), c), j)
        except TypeError:
            pass
    for j, c in enumerate(consts):
        if isinstance(c, tuple):
            for pos, item in enumerate(c):
                try:
                    i = index_of.get((type(item), item))
                except TypeError:
                    i = None
                if (
                    pos == 0 and i is not None and i < j - 1
                    and j - 1 not in first_use
                    and type(consts[j - 1]) is type(item) and _same(consts[j - 1], item)
                ):
                    # a fold's result, appended right before the tuple it
                    # went into (only the first item can be one)
                    i = j - 1
                if i is not None and i < j:
                    tuple_items.add(i)
                if isinstance(item, tuple):
                    # the optimizer appends each folded tuple anew: every
                    # copy before j may be this item
                    tuple_items.update(
                        i for i in range(j) if type(consts[i]) is tuple and consts[i] == item
                    )
    unused = [
        k for k in range(len(consts))
        if k not in first_use and k not in reserved and k not in tuple_items
        and isinstance(consts[k], FOLDABLE)
    ]

    unused_set = set(unused)
    entered_early = {
        j for j in first_use
        if j + 1 in first_use and first_use[j + 1] < first_use[j] and isinstance(consts[j], NUMBER)
    }
    foldable = [j for j in range(len(consts)) if j not in reserved and isinstance(consts[j], FOLDABLE)]
    op_rank = {sym: r for r, (sym, _) in enumerate(UNARY + BINARY)}
    memo = {}

    # The stack the code needs is reckoned before the optimizer runs: a
    # fold of two constants needed one more than its result does. Where the
    # code needs less than co_stacksize, a constant loaded with the stack
    # one short of it was folded.
    deep = set()
    sites = {}
    depth = stack_depth(code, sites)
    if depth is not None and depth < code.co_stacksize:
        deep = {
            j for j, d in sites.items()
            if d + 2 == code.co_stacksize and isinstance(consts[j], NUMBER)
        }

    # ...and a float nobody writes (0.16599999999999993): arithmetic's
    for j, c in enumerate(consts):
        if type(c) is float and len(repr(c).lstrip("-").replace(".", "").lstrip("0").split("e")[0]) >= 16:
            deep.add(j)

    def late_before(k):
        """The constants before k in the table first used after k is (or
        never): compiling adds constants in source order, so those that
        entered with a fold at k come first among them."""
        if k not in first_use:
            return []
        at = first_use[k]
        return [
            j for j in range(k)
            if j not in reserved and j not in tuple_items
            and (first_use.get(j, len(raw)) > at)
        ]

    # Constants the code loads that surely entered the table where first
    # loaded: those not numbers, and the numbers loaded before every string
    # after them in the table (a number a fold brought in early is loaded
    # after a later string, as a rule)
    later_string = [len(raw) + 1] * (len(consts) + 1)
    for i in range(len(consts) - 1, -1, -1):
        later_string[i] = later_string[i + 1]
        if i in first_use and not isinstance(consts[i], NUMBER + (tuple,)):
            later_string[i] = min(later_string[i], first_use[i])
    anchor_order = [
        i for i in sorted(first_use)
        if i not in reserved and (
            not isinstance(consts[i], NUMBER + (tuple,))
            or first_use[i] < later_string[i + 1]
        )
    ]

    def misplaced(tree, k):
        """1 when a leaf of the tree comes in the table after a constant the
        code first loads only after the fold at k: the leaf entered the table
        no earlier than that one, too late for the fold. (Strings and the
        like only: a number may have entered early, with a fold.)"""
        if k is None or k not in first_use:
            return 0
        at = first_use[k]
        for j in set(leaves(tree)):
            if any(first_use[i] > at for i in anchor_order if i < j):
                return 1
        return 0

    def late_prefix(tree, k):
        """0 when the tree's leaves that entered the table with the fold at
        k are the first of late_before(k), as compiling them there makes."""
        if k is None or k not in first_use:
            return 0
        late = late_before(k)
        if not late:
            return 0
        mine = set(leaves(tree)) & set(late)
        return 0 if mine == set(late[:len(mine)]) else 1

    # The optimizer appends its folds once the code is compiled: no fold
    # comes before a constant only the compiler adds (a code object)
    literal_end = max(
        [i for i, c in enumerate(code.co_consts) if hasattr(c, "co_code")] or [-1]
    )

    def candidates(k):
        """Expression trees that fold to consts[k]: (sym, operand trees...),
        an operand being ("leaf", j) or, for an unused constant (an
        intermediate of a chained fold), its own trees."""
        if k < literal_end:
            return []
        if k in memo:
            return memo[k]
        memo[k] = []  # no cycles
        value = consts[k]
        out = []
        if isinstance(value, FOLDABLE) and value != ():
            # (an empty tuple: the optimizer appends one per "()")
            pool = [j for j in unused if j < k]
            if not isinstance(value, tuple) and len(foldable) <= 400 and (
                late_before(k) or k in unused_set or k in in_unfolded_tuple or k in deep
                # a duplicate: the compiler shares equal constants, so only
                # folding appends a second
                or any(type(consts[j]) is type(value) and _same(consts[j], value) for j in range(k))
            ):
                # k is first used before constants that precede it in the
                # table (only the optimizer appends out of order), or never
                # (a step of a chained fold): a fold of any constants before
                # it (late_prefix checks those that entered the table with it)
                pool = [j for j in foldable if j < k]
            numbers = [j for j in foldable if j < k]
            for sym, fn in UNARY:
                for a in pool:
                    if _same(_apply(fn, consts[a]), value) and _int_kind_fits((consts[a],), value):
                        out.extend((sym, ta) for ta in operand_trees(a))
            # One operand may be a constant the code also uses elsewhere
            # (folding appends the result whatever its operands); the other,
            # left unused, is what shows there was a fold.
            for sym, fn in BINARY:
                pairs = {(a, b) for a in pool for b in numbers} | {(a, b) for a in numbers for b in pool}
                start = len(out)
                # a chained fold's step right before it first (the cap below)
                step = k - 1 if k - 1 in unused_set else None
                # (the step on the left, as the chain evaluates it)
                for a, b in sorted(pairs, key=lambda ab: (ab[0] != step, step not in ab, ab)):
                    if len(out) - start > 64:
                        break  # (each operator gets its share)
                    if not _types_fit(sym, consts[a], consts[b], value):
                        continue
                    if _same(_apply(fn, consts[a], consts[b]), value) and _int_kind_fits(
                        (consts[a], consts[b]), value
                    ):
                        # The optimizer folds only a run of constants: a
                        # binary fold on the right of another never chains.
                        out.extend(
                            (sym, ta, tb)
                            for ta in operand_trees(a)
                            for tb in operand_trees(b)
                            if not (tb[0] == "fold" and len(tb[2]) == 3)
                        )
        if _is_long(value) and -(2 ** 31) <= int(value) < 2 ** 31:
            # a long that a 32-bit int holds: some operand, or some step
            # (one that overflowed), was a long
            out = [
                t for t in out
                if any(_is_long(consts[j]) for j in list(leaves(t)) + list(expanded(t)))
            ]
        out.sort(key=lambda t: score(t, k, False))
        memo[k] = out
        return out

    def operand_trees(j):
        trees = [("leaf", j)]
        if j in unused_set:
            # an intermediate expands its own steps (the unused folds right
            # before it): those trees first
            found = sorted(candidates(j), key=lambda t: score(t, j))
            trees.extend(("fold", j, t) for t in found[:16])
            # and those using a constant that came into the table early
            # (with a fold, before the next constant, first used before it)
            trees.extend(
                ("fold", j, t) for t in found[16:64]
                if any(x in entered_early for x in leaves(t))
            )
            # and, as leftovers are consumed in order, any may come next:
            # the best two using each
            have = set(trees)
            per = {}
            for t in found[16:]:
                for x in set(leaves(t)) & unused_set:
                    if per.get(x, 0) < 2 and ("fold", j, t) not in have:
                        per[x] = per.get(x, 0) + 1
                        trees.append(("fold", j, t))
                        have.add(("fold", j, t))
        return trees

    def expanded(tree):
        """The intermediates tree expands (its "fold" nodes)."""
        if tree[0] == "leaf":
            return set()
        if tree[0] == "fold":
            return {tree[1]} | expanded(tree[2])
        return set().union(*(expanded(t) for t in tree[1:]))

    def required(k):
        """The intermediates of the fold at k: the optimizer appends each
        step of a chained fold, so the unused constants right before k."""
        out, j = set(), k - 1
        while j in unused_set and candidates(j):
            out.add(j)
            j -= 1
        return out

    def leaves(tree):
        """The constants tree's text adds, in order: a tuple literal adds its
        items (the tuple itself is appended when it is folded)."""
        if tree[0] == "fold":
            return leaves(tree[2])
        if tree[0] == "leaf":
            j = tree[1]
            value = consts[j]
            if isinstance(value, tuple) and value:
                found = []
                for item in value:
                    i = next((i for i in range(j) if _same(consts[i], item)), None)
                    if i is not None:
                        found.append(i)
                return found or [j]
            return [j]
        return [x for t in tree[1:] for x in leaves(t)]

    def intermediate(j):
        """Whether j is a step of a chained fold: unused, a fold itself, in a
        run of such that ends at a used fold (which consumes the run)."""
        if j not in unused_set or not candidates(j):
            return False
        m = j + 1
        while m in unused_set and candidates(m):
            m += 1
        return m in first_use and bool(candidates(m))

    def leaf_folds(tree):
        """Leaves that are intermediates: each belongs to its own fold, as an
        expansion, never as a value."""
        if tree[0] == "leaf":
            return 1 if intermediate(tree[1]) else 0
        if tree[0] == "fold":
            return leaf_folds(tree[2])
        return sum(leaf_folds(t) for t in tree[1:])

    def ops(tree):
        if tree[0] == "leaf":
            return []
        if tree[0] == "fold":
            return ops(tree[2])
        return [op_rank[tree[0]]] + [x for t in tree[1:] for x in ops(t)]

    def score(tree, k=None, intermediates=True):
        """Compiling adds constants in source order: the tree whose new
        constants come in table order, using the most leftovers, wins.
        (intermediates: count against the steps required(k) expects.)"""
        at = first_use.get(k) if k is not None else None
        seen = []
        for j in leaves(tree):
            old = at is not None and j in first_use and first_use[j] < at
            if j not in seen and not old:
                seen.append(j)
        inversions = sum(1 for x in range(len(seen)) for y in range(x + 1, len(seen)) if seen[x] > seen[y])
        covered = len(set(seen) & unused_set)
        rank = ops(tree)
        mismatch = len(expanded(tree) ^ required(k)) if k is not None and intermediates else 0
        return (misplaced(tree, k), mismatch + late_prefix(tree, k), leaf_folds(tree), inversions, -covered, len(rank), rank)

    best = {}

    def explain(k):
        if k not in best:
            found = candidates(k)
            best[k] = min(found, key=lambda t: score(t, k)) if found else None
        return best[k]

    # The folded run: from the end of the table backwards, while each constant is
    # explainable, and the referenced ones are first used in index order.
    tail, k = {}, len(consts) - 1
    last_use = None
    def item_fold(k):
        # a tuple item not otherwise used: a fold whose result went into a
        # folded tuple ("(60 + 94, 0)"), or the tuple's own literal item
        return (
            k in tuple_items and k not in first_use and k not in reserved
            and isinstance(consts[k], FOLDABLE)
        )

    while k >= 0 and (k in first_use or k in unused or item_fold(k)):
        if consts[k] is None and "None" in getattr(code, "co_names", ()) and k not in reserved:
            # the optimizer's own None (for the name None), appended among
            # the folds
            k -= 1
            continue
        if isinstance(consts[k], tuple):
            # A folded tuple: printing the tuple reproduces the fold, so it needs
            # no text, but it is part of the appended run; unless it is itself
            # the fold of an operation on others ("(x,) * 2").
            how = explain(k)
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

    # Each leftover operand (an unused constant, not itself a step of a
    # fold) entered the table with the first fold using it, and they enter in
    # source order, as the folds do: choose the folds together, consuming
    # the most leftovers in order, then each the best scored.
    # An item fold needs an appended tuple before it in the run: else it
    # is the literal item, compiled before the run.
    items = sorted(j for j in tail if item_fold(j))
    for j in items:
        duplicate = any(
            type(consts[i]) is type(consts[j]) and _same(consts[i], consts[j]) for i in range(j)
        )
        if not duplicate and not any(isinstance(consts[i], tuple) for i in range(k + 1, j)):
            for i in [i for i in tail if i <= j]:
                del tail[i]
            k = j
    # Each item fold goes into the nearest tuple after it holding its value,
    # and enters the table with that tuple's first use.
    item_in = {}
    taken = set()
    for j in sorted(
        j for j in tail
        if item_fold(j)
        or (j in unused_set and tail[j] is not None and not isinstance(consts[j], tuple))
    ):
        for t in range(j + 1, len(consts)):
            c = consts[t]
            if not isinstance(c, tuple) or t not in first_use:
                continue
            # only the first item: a fold leaves NOPs before its result,
            # which keep the items before it from folding into the tuple
            pos = [
                p for p, x in enumerate(c[:1])
                if (t, p) not in taken and _same(_as_value(x), consts[j])
            ]
            if pos:
                taken.add((t, pos[0]))
                item_in[j] = (t, pos[0])
                first_use[j] = first_use[t]
                break
        else:
            if item_fold(j):
                del tail[j]
    folds = sorted(j for j in tail if j in first_use and tail[j] is not None)
    # A used constant can be a leftover too: one that entered the table
    # early (a later constant, not a fold, is first used before it).
    run_start = k + 1  # the appended run: tail, and its tuples
    plain = [i for i in first_use if i < run_start and i not in reserved]
    early = set()
    for j in foldable:
        if j in first_use and j not in tail and any(
            i > j and first_use[i] < first_use[j] for i in plain
        ):
            early.add(j)
    strong = set(early)
    # ...or one before an unused leftover in the table: that leftover came
    # with a fold, which may have brought this one too
    for j in foldable:
        if j in first_use and j < run_start and j not in tail and any(
            j < u < run_start and u < min(tail or [run_start]) for u in unused_set
        ):
            early.add(j)
    extra = unused_set | early
    # leftovers that surely came with a fold: unused, early, or first used
    # only after the first fold's code (the table had them before that)
    first_fold = min([first_use[f] for f in folds] or [len(raw)])
    sure = unused_set | strong | {j for j in early if first_use[j] > first_fold}
    leftovers = sorted(extra - set(tail))
    # a None the optimizer appended (for the name None) is out of source order
    appended_none = {
        i for i in plain if consts[i] is None and "None" in getattr(code, "co_names", ())
    }
    # (a leftover that surely came with a fold is out of compile order)
    anchors = [i for i in plain if i not in strong and i not in appended_none]

    def window(j):
        """Where the fold that brought leftover j was compiled: after the
        constants before j in the table were first used, before those after."""
        # (the leftovers next to j in the table came with the same folds:
        # where they are first used says nothing of it)
        def kin(i):
            return i in sure and isinstance(consts[i], NUMBER) == isinstance(consts[j], NUMBER)

        a, b = j, j
        while kin(a - 1):
            a -= 1
        while kin(b + 1):
            b += 1
        lo = max([first_use[i] for i in anchors if i < a] or [-1])
        hi = min([first_use[i] for i in anchors if i > b] or [len(raw)])
        return lo, hi
    def choose(start):
        """The folds' trees when the appended run starts at start: unused
        constants before it are leftover operands, consumed in order; those
        from it on are steps of chained folds, each expanded by one.
        (cost, trees)."""
        inter = {u for u in unused_set if u >= start}
        lefts = sorted(x for x in extra if x < start)
        position = {x: n for n, x in enumerate(lefts)}
        banned = inter | set(folds)
        states = {(0, frozenset()): (0, [], frozenset())}
        for j in folds:
            # its steps: the appended run's unused constants right before it
            steps, u = set(), j - 1
            while u in inter:
                steps.add(u)
                u -= 1
            fit = [
                t for t in sorted(candidates(j), key=lambda t: score(t, j, False))
                if expanded(t) <= steps and not set(leaves(t)) & banned
            ]
            options = fit[:48]
            # leftovers are consumed in order, so any may come next: the
            # best two using each
            per = {}
            for t in fit[48:]:
                for x in set(leaves(t)) & unused_set:
                    if per.get(x, 0) < 2:
                        per[x] = per.get(x, 0) + 1
                        options.append(t)
                        break
            if not options:
                options = sorted(candidates(j), key=lambda t: score(t, j, False))[:1]
            nxt = {}
            for (p, _), (cost, chosen, done) in states.items():
                for rank, t in enumerate(options):
                    # leftovers already consumed may recur (constants are
                    # shared); the new ones must come next, in order
                    mine = sorted(
                        (x for x in set(leaves(t)) if x in position and position[x] >= p),
                        key=position.get,
                    )
                    # an early one that no fold takes may be passed over, an
                    # unused one may not
                    q = position[mine[-1]] + 1 if mine else p
                    passed = [x for x in lefts[p:q] if x not in mine]
                    c = (cost + rank - 100 * sum(1 for x in mine if x in sure)
                         + 1000 * sum(1 for x in passed if x in unused_set)
                         + 150 * sum(1 for x in mine if x in sure
                                    and not window(x)[0] <= first_use[j] <= window(x)[1]))
                    key = (q, done | expanded(t))
                    if key not in nxt or c < nxt[key][0]:
                        nxt[key] = (c, chosen + [t], done | expanded(t))
            # per position and steps expanded, the cheapest (the steps left
            # unexpanded cost at the end); the cheapest few hundred
            states = dict(sorted(nxt.items(), key=lambda kv: kv[1][0])[:400])
        best = None
        for (q, _), (c, chosen, done) in states.items():
            c += 1000 * sum(1 for x in lefts[q:] if x in unused_set)
            c += 1000 * len(inter - done)
            if best is None or c < best[0]:
                best = (c, chosen)
        return best

    if folds:
        starts = [run_start]
        while starts[-1] < folds[0] and starts[-1] in unused_set and len(starts) < 40:
            starts.append(starts[-1] + 1)
        results = [(choose(st), st) for st in starts]
        (cost, chosen), start = min(results, key=lambda r: (r[0][0], -r[1]))
        for j, t in zip(folds, chosen):
            tail[j] = t

    def prec(tree):
        if tree[0] == "fold":
            return prec(tree[2])
        if tree[0] == "leaf":
            text = better_repr(shown[tree[1]], version)
            return PREC_UNARY if text.startswith("-") else 0
        return PREC_UNARY if len(tree) == 2 else PREC[tree[0]]

    def render(tree, parent=None, right=False):
        """tree's text in parts, parenthesised as Python's precedence needs
        under an operator of precedence parent (right: as its right operand;
        "**" groups to the right, the others to the left)."""
        if tree[0] == "fold":
            return render(tree[2], parent, right)
        if tree[0] == "leaf":
            inner = [(True, better_repr(shown[tree[1]], version))]
        elif len(tree) == 2:
            inner = [(False, tree[0])] + render(tree[1], PREC_UNARY, True)
        else:
            p = PREC[tree[0]]
            inner = (
                render(tree[1], p, False)
                + [(False, " %s " % tree[0])]
                + render(tree[2], p, True)
            )
        mine = prec(tree)
        if parent is not None and mine and (
            mine > parent
            or (mine == parent and (right != (parent == PREC["**"])))
            or (parent == PREC["**"] and mine == PREC_UNARY and not right)
        ):
            return [(False, "(")] + inner + [(False, ")")]
        return inner

    def parts(k):
        return render(tail[k])

    out = {k: (parts(k), prec(tail[k])) for k in tail if k in first_use and k not in item_in}
    by_tuple = {}
    for j, (t, p) in item_in.items():
        if tail.get(j) is not None:
            by_tuple.setdefault(t, {})[p] = render(tail[j])
    for t, at in by_tuple.items():
        pieces = [(False, "(")]
        for p, x in enumerate(shown[t]):
            if p:
                pieces.append((False, ", "))
            pieces += at.get(p) or [(True, better_repr(x, version))]
        if len(shown[t]) == 1:
            pieces.append((False, ","))
        pieces.append((False, ")"))
        out[t] = (pieces, 0)
    return out


def annotate_folded(tokens, code, version) -> None:
    """Swap the value of each LOAD_CONST of a folded constant for its expression."""
    if version >= (3, 0) or not hasattr(code, "co_code"):
        return
    from uncompyle6.util import is_unoptimized

    if is_unoptimized(code):
        return  # the optimizer left it alone: nothing is folded
    folded = folded_constants(code, version)
    if not folded:
        return
    for t in tokens:
        # (ADD_VALUE: an item of a constant list the scanner collected)
        if t.kind in ("LOAD_CONST", "ADD_VALUE") and t.attr in folded:
            pieces, prec = folded[t.attr]
            t.pattr = FoldedConst("".join(x for _, x in pieces), pieces, prec)
