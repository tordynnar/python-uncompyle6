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
    # if c: <then>  elif ...  (child 2 an elif_else or elif_elif)
    "ifstmt_elif": ("%|if %c:\n%+%c%-%c", 0, 1, 2),
    "elif_else": ("%|elif %c:\n%+%c%-%|else:\n%+%c%-", 0, 1, 2),
    "elif_elif": ("%|elif %c:\n%+%c%-%c", 0, 1, 2),
    "elif_only": ("%|elif %c:\n%+%c%-", 0, 1),
}


# if/elif kinds with an else: the else block's index (the then block is 1)
ELSE_INDEX = {
    "ifstmt_else": 2, "elif_else": 2,
    "ifelsestmt": 3, "ifelsestmtc": 3, "ifelsestmtl": 3,
    "elifelsestmt": 3, "elifelsestmtr": 2,
}


# if statements that continue an elif chain, as its next links
AS_ELIF = {
    "ifelifstmt": "elifelifstmt", "ifelsestmt": "elifelsestmt",
    "ifstmt_else": "elif_else", "ifstmt_elif": "elif_elif",
}


def chain_elifs(deparser, ast) -> None:
    """Under line layout, "else: if c: <returns> / rest" whose if starts
    right after the then block (no line for "else:") was "elif c: <returns>
    else: rest"."""
    from uncompyle6.semantics.linelayout import _max_line, node_line

    def inner_if(else_body):
        items = _flat_stmts(else_body) if _is_stmt_list(else_body) else [else_body]
        if not items:
            return None
        first = unwrap(items[0])
        if len(items) == 1 and first.kind in AS_ELIF:
            return first, None
        if len(items) == 1 and first.kind == "iflaststmt" and len(first) >= 2:
            return first, []
        if first.kind != "ifstmt" or len(first) < 2:
            return None
        body = first[1]
        if body.kind == "_ifstmts_jump" and len(body):
            body = body[0]
        if len(items) > 1 and not ends_in_return(body):
            return None  # the rest runs after the if: not its else
        return first, items[1:]

    def visit(node):
        if not isinstance(node, SyntaxTree):
            return
        for child in node:
            visit(child)
        idx = ELSE_INDEX.get(node.kind)
        if idx is None or len(node) <= idx:
            return
        else_body = node[idx]
        while else_body.kind in ("else_suite", "else_suitec", "else_suitel", "suite_stmts", "c_stmts") \
                and len(else_body) == 1 and isinstance(else_body[0], SyntaxTree) \
                and else_body[0].kind in ("suite_stmts", "c_stmts", "stmts", "_stmts", "l_stmts"):
            else_body = else_body[0]
        if else_body.kind in ("else_suite", "else_suitec", "else_suitel"):
            if not all(isinstance(c, SyntaxTree) for c in else_body):
                return
            else_body = SyntaxTree("stmts", _flat_stmts(else_body))
        else:
            else_body = SyntaxTree("stmts", list(else_body))
        found = inner_if(else_body)
        if found is None:
            return
        first, rest = found
        if_line = node_line(first)
        then_last = _max_line(node[1], None)
        if not (if_line and then_last and if_line <= then_last + 1):
            return
        if rest is None:
            # a whole chain: it continues this one
            first.kind = AS_ELIF[first.kind]
            new = first
        elif rest:
            new = SyntaxTree("elif_else", [first[0], first[1], SyntaxTree("stmts", rest)])
            visit(new)
        else:
            new = SyntaxTree("elif_only", [first[0], first[1]])
        node[:] = [node[0], node[1], new]
        node.kind = "elif_elif" if node.kind.startswith("elif") else "ifstmt_elif"
        deparser.TABLE_DIRECT.update(TEMPLATES)

    visit(ast)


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


def fix_final_else(deparser, ast, code, allow_compound=False, fits=None) -> None:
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
        found = last_else_split(body, allow_compound, fits)
        if found is not None:
            k, new = found
            del ast[k:]
            ast.append(new)
            deparser.TABLE_DIRECT.update(TEMPLATES)


def _handlers_return(handlers) -> bool:
    """Whether every except clause in handlers ends in a return (whose jump
    out the optimizer drops: nothing then shows where the clause went)."""
    suites, stack = [], [handlers]
    while stack:
        n = stack.pop()
        if not isinstance(n, SyntaxTree):
            continue
        if n.kind.startswith(("while", "for", "try")) and n is not handlers:
            continue
        if n.kind.startswith("except_suite"):
            suites.append(n)
            continue
        stack.extend(n)
    if not suites:
        return False
    for suite in suites:
        stmts = [
            c for c in suite
            if isinstance(c, SyntaxTree) and not c.kind.lower().startswith(("come_from", "jmp", "jump"))
        ]
        if not stmts or not ends_in_return(stmts[-1]):
            return False
    return True


def last_else_split(body, allow_compound=False, fits=None):
    """In a run of statements ending in a return, the last "if c: <returns>"
    (or try/except) with the statements after it put under its else:
    (index, the new statement), or None when there is none (or a compound
    statement comes first)."""
    if not body or not ends_in_return(body[-1]):
        return None
    fallback = None
    for k in range(len(body) - 2, -1, -1):
        node = unwrap(body[k])
        if node.kind == "ifstmt" and len(node) >= 2 and ends_in_return(node[1]):
            rest = body[k + 1:]
            if fits is not None and not fits(node, rest):
                # no line for its "else:": an earlier if's (or, failing
                # that, this one's after all)
                if fallback is None:
                    fallback = (k, node, rest)
                continue
            if allow_compound or not any(is_compound(s) for s in rest):
                else_body = SyntaxTree("stmts", rest)
                return k, SyntaxTree("ifstmt_else", [node[0], node[1], else_body])
            return None
        if node.kind == "try_except" and len(node) >= 4 and _handlers_return(node[3]):
            # "try: ... except ...: <returns>" then the rest: the rest goes
            # under the try's else
            rest = body[k + 1:]
            if fits is not None and not fits(node, rest):
                continue  # no line for its "else:"
            if allow_compound or not any(is_compound(s) for s in rest):
                else_body = SyntaxTree("stmts", rest)
                return k, SyntaxTree("tryelsestmt", list(node[:4]) + [else_body])
            return None
        if is_compound(node) and not allow_compound:
            return None
    if fallback is not None:
        k, node, rest = fallback
        return k, SyntaxTree("ifstmt_else", [node[0], node[1], SyntaxTree("stmts", rest)])
    return None


def _jump_target(tok):
    try:
        return int(tok.pattr)
    except (TypeError, ValueError):
        return None


def _first_jump(node):
    """The target of node's first instruction, if that is an unconditional
    jump (a continue statement)."""
    best = None
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, SyntaxTree):
            stack.extend(n)
        elif isinstance(getattr(n, "offset", None), int) and n.offset >= 0:
            if best is None or n.offset < best.offset:
                best = n
    if best is not None and best.kind in ("JUMP_ABSOLUTE", "JUMP_BACK", "CONTINUE", "JUMP_FORWARD"):
        return _jump_target(best)
    return None


def _clause_exits(handlers):
    """The targets of the jumps closing handlers' except clauses (the last
    child of each except_suite): not jumps inside them (continue, an if's
    jump threaded to a loop's head)."""
    out = []
    stack = [handlers]
    while stack:
        n = stack.pop()
        if not isinstance(n, SyntaxTree):
            continue
        if n.kind.startswith(("while", "for", "try")) and n is not handlers:
            continue
        if (n.kind.startswith("except_suite") or n.kind == "except") and len(n):
            # (a bare "except:" holds its statements and closing jump itself)
            last = n[-1]
            while isinstance(last, SyntaxTree) and len(last) == 1:
                last = last[0]
            if getattr(last, "kind", "") in ("JUMP_FORWARD", "JUMP_ABSOLUTE", "JUMP_BACK"):
                t = _jump_target(last)
                if t is not None:
                    out.append(t)
            continue
        stack.extend(n)
    return out


def _jump_targets(node):
    """Targets of the unconditional jumps in node that close its blocks: not
    those of loops inside it (continue, a loop's jump back)."""
    out = []
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, SyntaxTree):
            if n.kind.startswith(("while", "for", "forelse", "whileelse")):
                continue
            stack.extend(n)
        elif getattr(n, "kind", "") in ("JUMP_FORWARD", "JUMP_ABSOLUTE", "JUMP_BACK"):
            t = _jump_target(n)
            if t is not None:
                out.append(t)
    return out


def _first_offset(node):
    best = None
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, SyntaxTree):
            stack.extend(n)
        elif isinstance(getattr(n, "offset", None), int) and n.offset >= 0:
            if best is None or n.offset < best:
                best = n.offset
    return best


def _is_stmt_list(n) -> bool:
    return isinstance(n, SyntaxTree) and (
        n.kind.endswith(("stmts", "stmts_opt")) or n.kind in ("lastc_stmt", "lastl_stmt")
    ) and n.kind not in ("sstmt", "stmt")


def _flat_stmts(n):
    """n's statements, through nested statement lists."""
    out = []
    for c in n:
        if _is_stmt_list(c):
            out.extend(_flat_stmts(c))
        else:
            out.append(c)
    return out


def fix_try_else(ast) -> None:
    """Python 2: "try: A / except: B / else: C" parsed as a try/except
    followed by C. The except clauses jump past the else block, the try body
    to its start: statements after a try/except that start before where its
    handlers jump to are its else block."""

    def visit(node):
        if not isinstance(node, SyntaxTree):
            return
        if _is_stmt_list(node):
            items = _flat_stmts(node)
            if fix(items):
                node[:] = items
        for child in node:
            visit(child)

    def fix(node) -> bool:
        changed = False
        i = 0
        while i < len(node):
            child = node[i]
            inner = unwrap(child) if isinstance(child, SyntaxTree) else child
            if (
                isinstance(inner, SyntaxTree)
                and inner.kind == "try_except"
                and len(inner) >= 4
                and i + 1 < len(node)
            ):
                # where each except clause jumps when it ends
                targets = _clause_exits(inner[3])
                start_try = _first_offset(inner)
                back = [t for t in targets if start_try is not None and t < start_try]
                if back and _first_jump(node[i + 1]) in back:
                    # threaded through the jump that follows the try (a
                    # continue): no else
                    back = []
                if back:
                    # threaded to a loop's head: past the else, which runs
                    # to the end of the loop body
                    end = float("inf")
                else:
                    forward = [t for t in targets if start_try is None or t > start_try]
                    end = max(forward) if forward else None
                k = i + 1
                while k < len(node) and end is not None:
                    start = _first_offset(node[k])
                    if start is None or start >= end or not isinstance(node[k], SyntaxTree):
                        break
                    k += 1
                if k > i + 1:
                    else_body = SyntaxTree("stmts", list(node[i + 1:k]))
                    new = SyntaxTree("tryelsestmt", list(inner[:4]) + [else_body])
                    node[i:k] = [new]
                    changed = True
            i += 1
        return changed

    visit(ast)


IF_CHAIN_HEADS = ("ifstmt", "ifelifstmt")


def _open_tail(node):
    """The open last link (an if or elif with no else) that ends the if
    chain node: its own last link, or the one ending a chain that is the last
    statement of its final else, and so on. (last or None, links, nested)."""
    links, nested = [], False
    for _ in range(20):
        if node.kind in IF_CHAIN_HEADS:
            last, chain = _chain_last(node)
            links += chain
            if last is not None:
                if last is node:
                    last._chain_head = True
                return last, links, nested
            final = chain[-1]
        elif nested and node.kind in ("iflaststmt", "iflaststmtl") and len(node) >= 2:
            links.append(node)
            node._chain_head = True
            return node, links, nested
        elif node.kind in ELSE_INDEX:
            links.append(node)
            final = node
        else:
            return None, links, nested
        idx = ELSE_INDEX.get(final.kind)
        if idx is None:
            # its else block, wherever the rule put it
            for n in range(len(final) - 1, 1, -1):
                if isinstance(final[n], SyntaxTree) and final[n].kind.startswith("else_suite"):
                    idx = n
                    break
        if idx is None or idx >= len(final) or not isinstance(final[idx], SyntaxTree):
            return None, links, nested
        body = final[idx]
        while body.kind in ("else_suite", "else_suitec", "suite_stmts", "lastc_stmt") and len(body) == 1:
            body = body[0]
        items = _flat_stmts(body) if _is_stmt_list(body) else [body]
        if not items or not isinstance(items[-1], SyntaxTree):
            return None, links, nested
        node = unwrap(items[-1])
        nested = True
    return None, links, nested


def _chain_last(node):
    """The last link of an if/elif chain with no final else (an ifstmt or
    elifstmt), the links on the way, or (None, links) if it ends in else."""
    links = [node]
    while node.kind in ("ifelifstmt", "elifelifstmt") and len(node) >= 4:
        nxt = node[3]
        while isinstance(nxt, SyntaxTree) and nxt.kind in (
            "else_suite", "else_suitec", "suite_stmts", "c_stmts", "stmts", "_stmts",
            "sstmt", "stmt", "lastc_stmt", "lastl_stmt",
        ) and len(nxt) == 1:
            nxt = nxt[0]
        if not isinstance(nxt, SyntaxTree):
            return None, links
        node = nxt
        links.append(node)
    if node.kind in ("ifstmt", "elifstmt", "iflaststmt", "iflaststmtl") and len(node) >= 2:
        return node, links
    return None, links


def _then_jumps(link):
    """Forward targets of the jumps that end link's then block."""
    out = []
    for child in link[1:]:
        stack = [child]
        while stack:
            n = stack.pop()
            if isinstance(n, SyntaxTree):
                if n.kind.startswith(("if", "elif", "for", "while", "try", "with")):
                    continue  # nested statements' own jumps
                if n.kind.endswith("stmts") or n.kind in ("sstmt", "stmt", "c_stmts_opt"):
                    continue  # the block's statements
                stack.extend(n)
            elif getattr(n, "kind", "") in ("JUMP_FORWARD", "JUMP_ABSOLUTE"):
                t = _jump_target(n)
                if t is not None and isinstance(n.offset, int) and t > n.offset:
                    out.append(t)
    return out


def fix_if_else(deparser, ast) -> None:
    """Python 2: an if/elif chain whose blocks jump past the statements that
    follow it: those statements were its last else block (the parser ended
    the chain early, after a link whose jump the optimizer threaded)."""

    def visit(node):
        if not isinstance(node, SyntaxTree):
            return
        if _is_stmt_list(node):
            items = _flat_stmts(node)
            if fix(items):
                node[:] = items
        for child in node:
            visit(child)

    def fix(node) -> bool:
        changed = False
        i = 0
        while i < len(node):
            child = node[i]
            inner = unwrap(child) if isinstance(child, SyntaxTree) else child
            if (
                isinstance(inner, SyntaxTree)
                and (inner.kind in IF_CHAIN_HEADS or inner.kind in ELSE_INDEX)
                and i + 1 < len(node)
                and isinstance(node[i + 1], SyntaxTree)
            ):
                last, links, nested = _open_tail(inner)
                targets = [t for link in links for t in _then_jumps(link)]
                nxt_start = _first_offset(node[i + 1])
                if nested and last is not None:
                    # the open link is in a final else: it must jump past too
                    own = _then_jumps(last)
                    if not own or max(own) <= (nxt_start or 0):
                        last = None
                if last is not None and targets and nxt_start is not None and max(targets) > nxt_start:
                    end = max(targets)
                    k = i + 1
                    while k < len(node) and isinstance(node[k], SyntaxTree):
                        start = _first_offset(node[k])
                        if start is None or start >= end:
                            break
                        k += 1
                    rest = SyntaxTree("stmts", list(node[i + 1:k]))
                    kind = "ifstmt_else" if last is inner or getattr(last, "_chain_head", False) else "elif_else"
                    new_last = SyntaxTree(kind, [last[0], last[1], rest])
                    if last is inner:
                        node[i] = new_last
                    else:
                        _replace(node[i], last, new_last)
                    del node[i + 1:k]
                    deparser.TABLE_DIRECT.update(TEMPLATES)
                    changed = True
            i += 1
        return changed

    visit(ast)


def _replace(tree, old, new) -> bool:
    for k, child in enumerate(tree):
        if child is old:
            tree[k] = new
            return True
        if isinstance(child, SyntaxTree) and _replace(child, old, new):
            return True
    return False
