"""Choose between ``if c: return x / else: rest`` and ``if c: return x / rest``
at the end of a Python 2 function, from the bytecode.

The two compile to the same instructions except at the very end. After a
statement whose last block can fall through (an ``if``/``else``), the compiler
adds the implicit ``LOAD_CONST None; RETURN_VALUE``; when the body's last
statement is itself a ``return``, the compiler (and the peephole optimizer,
which drops unreachable code after a ``return``) leaves nothing after it. So a
dead trailing ``return None`` (one no jump reaches, right after a
``RETURN_VALUE``) means the function ended in a compound statement: the final
``if`` had an ``else:``. Without it, it had none.

The parser cannot see this (the trailing return is trimmed or printed as a bare
``return`` that the compiler then drops), so this fixes the tree up afterwards:

* no dead return, and the body ends in ``ifelsestmtr`` (``if`` whose branch
  returns, followed by statements that return): print it without ``else:``;
* a dead return, and the body ends in an ``ifstmt`` whose branch returns,
  followed by plain statements ending in a ``return``: put those under
  ``else:``.
"""

from uncompyle6.parsers.treenode import SyntaxTree

LOAD_CONST, RETURN_VALUE = 100, 83
HAVE_ARGUMENT = 90
JREL = frozenset((93, 110, 120, 121, 122, 143))  # FOR_ITER JUMP_FORWARD SETUP_*
JABS = frozenset((111, 112, 113, 114, 115, 119))  # JUMP_IF_*, JUMP_ABSOLUTE, POP_JUMP_*, CONTINUE_LOOP

TEMPLATES = {
    # if c: <then>  then the else statements at the same level, no "else:"
    "ifelsestmtr_noelse": ("%|if %c:\n%+%c%-%c", 0, 1, -1),
    # if c: <then>  else: <rest>
    "ifstmt_else": ("%|if %c:\n%+%c%-%|else:\n%+%c%-", 0, 1, 2),
}


def has_dead_trailing_return(co_code, co_consts) -> bool:
    """True when Python 2 bytecode ends in an unreachable ``return None``."""
    code = bytearray(co_code)
    n = len(code)
    if n < 5 or code[-1] != RETURN_VALUE or code[-4] != LOAD_CONST:
        return False
    if co_consts[code[-3] | (code[-2] << 8)] is not None:
        return False
    starts, targets, i = [], set(), 0
    while i < n:
        op = code[i]
        starts.append(i)
        if op >= HAVE_ARGUMENT:
            arg = code[i + 1] | (code[i + 2] << 8)
            if op in JREL:
                targets.add(i + 3 + arg)
            elif op in JABS:
                targets.add(arg)
            i += 3
        else:
            i += 1
    if len(starts) < 3 or starts[-2] != n - 4 or n - 4 in targets:
        return False
    return code[starts[-3]] == RETURN_VALUE


def unwrap(node):
    while node.kind in ("sstmt", "stmt") and len(node) >= 1:
        node = node[0]
    return node


def ends_in_return(node) -> bool:
    node = unwrap(node)
    if node.kind.startswith("return"):
        return True
    if isinstance(node, SyntaxTree) and len(node) and node.kind in (
        "stmts", "return_stmts", "return_if_stmts", "_stmts", "l_stmts", "suite_stmts",
    ):
        return ends_in_return(node[-1])
    return False


def is_compound(node) -> bool:
    kind = unwrap(node).kind
    return kind.startswith(("if", "elif", "while", "for", "try", "with", "tryelse"))


def fix_final_else(deparser, ast, code, allow_compound=False) -> None:
    if deparser.version >= (3, 0) or ast != "stmts" or not len(ast):
        return
    dead = has_dead_trailing_return(code.co_code, code.co_consts)
    last = unwrap(ast[-1])

    if not dead and last.kind == "ifelsestmtr":
        last.kind = "ifelsestmtr_noelse"
        deparser.TABLE_DIRECT.update(TEMPLATES)
        return

    if dead:
        # [..., ifstmt(test, then-returns), stmt, ..., stmt ending in return, (bare return)]
        body = list(ast)
        tail = unwrap(body[-1])
        if len(body) >= 2 and tail.kind == "return" and deparser.is_return_none(tail) and ends_in_return(body[-2]):
            body = body[:-1]  # the dead return itself, printed as a bare "return"
        found = last_else_split(body, allow_compound)
        if found is not None:
            k, new = found
            del ast[k:]
            ast.append(new)
            deparser.TABLE_DIRECT.update(TEMPLATES)


def last_else_split(body, allow_compound=False):
    """In a run of statements ending in a return, the last "if c: <returns>"
    (or try/except) with the statements after it put under its else:
    (index, the new statement), or None when there is none (or a compound
    statement comes first)."""
    if not body or not ends_in_return(body[-1]):
        return None
    for k in range(len(body) - 2, -1, -1):
        node = unwrap(body[k])
        if node.kind == "ifstmt" and len(node) >= 2 and ends_in_return(node[1]):
            rest = body[k + 1:]
            if allow_compound or not any(is_compound(s) for s in rest):
                else_body = SyntaxTree("stmts", rest)
                return k, SyntaxTree("ifstmt_else", [node[0], node[1], else_body])
            return None
        if node.kind == "try_except" and len(node) >= 4:
            # "try: ... except ...: <returns>" then the rest: the rest goes
            # under the try's else
            rest = body[k + 1:]
            if allow_compound or not any(is_compound(s) for s in rest):
                else_body = SyntaxTree("stmts", rest)
                return k, SyntaxTree("tryelsestmt", list(node[:4]) + [else_body])
            return None
        if is_compound(node) and not allow_compound:
            return None
    return None
