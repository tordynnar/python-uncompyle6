#  Copyright (c) 2026 by the eve-fidelity fork's authors
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
"""Put decompiled Python 2.7 source on the lines the original had.

Python 2.7's compiler records a line in co_lnotab at a "set point": the first
instruction of each statement (even one on the same line as the statement
before: the entry then adds 0 to the line), the first instruction of an
except clause, and the first instruction of an expression that starts on a
later line than any part of the statement evaluated so far. A string literal
over several lines counts as being on its last line. Nothing else (a def or
class keyword under decorators, else:, finally:) is recorded.

So the source compiles to the original's co_lnotab and co_firstlineno when:
  - each statement whose first instruction is a set point starts on that
    line: padded down with blank lines, or joined onto the line before with
    "; " (or after a header's ":") when the original had both on one line;
  - each expression whose first instruction is a set point within a
    statement starts on that line, reached by backslash continuations;
  - nothing else starts a new line where the original did not: the
    decompiler's own line breaks (long dicts, lists, blank lines between
    definitions) are off.

The walker tags each code object's tokens with the set points (tag_tokens),
then asks here, as it writes a node, where the node belongs. Placement only
moves down: a node whose line has already passed is written where it falls,
and the bytecode comparison shows it.
"""

import os

from uncompyle6.scanners.tok import Token

# Python 2.7, not PyPy: other versions' compilers record lines differently.
def enabled(version, is_pypy) -> bool:
    return (
        tuple(version[:2]) == (2, 7)
        and not is_pypy
        and not os.environ.get("UNCOMPYLE6_NO_LINE_LAYOUT")
    )


def set_points(code):
    """[(offset, [line, ...])] for the entries Python 2.7's compiler put in
    co_lnotab.

    Unlike dis.findlinestarts, an entry that does not change the line (a second
    statement on the same line) is kept. A delta too big for one byte pair was
    split over several pairs: those are merged back. Several lines at one
    offset are entries the peephole optimizer moved together: a constant it
    folded (a tuple, 2 ** 32) whose source spanned those lines.
    """
    lnotab = code.co_lnotab
    if isinstance(lnotab, str):
        lnotab = lnotab.encode("latin-1")
    pairs = list(zip(lnotab[0::2], lnotab[1::2]))
    addr, line = 0, code.co_firstlineno
    points = {0: [line]}
    i = 0
    while i < len(pairs):
        first = i == 0
        b, d = pairs[i]
        addr += b
        line += d
        # A bytecode delta over 255 is written as (255, 0) pairs first, and a
        # line delta over 255 as (b, 255) then (0, 255)...: those continue.
        while i + 1 < len(pairs) and (
            (b == 255 and d == 0) or (d == 255 and pairs[i + 1][0] == 0)
        ):
            i += 1
            b, d = pairs[i]
            addr += b
            line += d
        if addr == 0 and first and getattr(code, "co_name", "") != "<module>":
            # the first line is not co_firstlineno (a def's or decorator's
            # line); a module's is its first statement's
            points[0] = [line]
        else:
            points.setdefault(addr, []).append(line)
        i += 1
    return sorted(points.items())


def _int_offset(token):
    """A real instruction's offset; None for tokens the scanner or the tree
    transform made up (COME_FROM "12_0", or -1)."""
    off = getattr(token, "offset", None)
    return off if isinstance(off, int) and off >= 0 else None


def tag_tokens(tokens, code) -> None:
    """Give each token that starts a recorded line its line, as token._lineset
    (the first, if several: see set_points; all of them in token._linelist).

    A set point's instruction may have no token of its own (the scanner
    folded it away): the next token before the following set point takes it.
    """
    pts = set_points(code)
    toks = [t for t in tokens if isinstance(t, Token) and _int_offset(t) is not None]
    j = 0
    for k, (off, lines) in enumerate(pts):
        end = pts[k + 1][0] if k + 1 < len(pts) else None
        while j < len(toks) and toks[j].offset < off:
            j += 1
        if j < len(toks) and (end is None or toks[j].offset < end):
            toks[j]._lineset = lines[0]
            if len(lines) > 1:
                toks[j]._linelist = lines



def first_token(node):
    """The token of node evaluated first (lowest offset), or None."""
    if isinstance(node, Token):
        return node if _int_offset(node) is not None else None
    best = None
    for child in node:
        t = first_token(child)
        if t is not None and (best is None or t.offset < best.offset):
            best = t
    return best


def _max_line(node, skip) -> int:
    """The latest recorded line under node, outside skip."""
    if node is skip:
        return 0
    if isinstance(node, Token):
        return getattr(node, "_lineset", 0) or 0
    best = 0
    for child in node:
        best = max(best, _max_line(child, skip))
    return best


def _code_firstlineno(node, earliest=False):
    """co_firstlineno of the last code object loaded in node: a def's or
    class's own body (decorator arguments and defaults come before it);
    with earliest, of the first (a comprehension's own)."""
    found = None
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, Token):
            first = getattr(n.attr, "co_firstlineno", None)
            if first is not None and (
                found is None or (n.offset < found[0] if earliest else n.offset > found[0])
            ):
                if isinstance(n.offset, int):
                    found = (n.offset, first)
        elif n is not None and hasattr(n, "__iter__"):
            stack.extend(n)
    return found[1] if found else None


def _min_code_line(node):
    """The smallest co_firstlineno of the code objects node loads."""
    found = None
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, Token):
            first = getattr(n.attr, "co_firstlineno", None)
            if first is not None and (found is None or first < found):
                found = first
        elif n is not None and hasattr(n, "__iter__"):
            stack.extend(n)
    return found


def place_module_global(text, names):
    """text with "global <names>" on a blank line between two module-level
    statements, or None if there is none. A global statement compiles to
    nothing, but it sets the line: on a line of its own before another
    statement it changes no line entry (last, it would give the module's
    closing return one)."""
    lines = text.split("\n")
    start = 0
    for i, line in enumerate(lines):
        if line.startswith("from __future__ import"):
            start = i + 1
    in_string = False
    for i, line in enumerate(lines):
        if line.count('"""') % 2 or line.count("'''") % 2:
            in_string = not in_string
        if i < start or in_string or line.strip():
            continue
        prev = next((lines[k] for k in range(i - 1, -1, -1) if lines[k].strip()), "")
        nxt = next((lines[k] for k in range(i + 1, len(lines)) if lines[k].strip()), None)
        if nxt is None or nxt[0] in " \t)]}#" or prev.rstrip().endswith(("\\", ",", "(", "[", "{")):
            continue
        lines[i] = "global %s" % ", ".join(names)
        return "\n".join(lines)
    return None


def node_line(node):
    """The line node's first instruction starts, if that is a set point."""
    try:
        t = first_token(node)
    except TypeError:
        return None
    return getattr(t, "_lineset", None) if t is not None else None


def _is_list(node) -> bool:
    kind = node.kind
    return kind in LineLayout.BLOCK_PARTS or kind.endswith(("stmts", "stmts_opt", "suite"))


def _ends_in_lineless_pass(node) -> bool:
    while not isinstance(node, Token) and len(node):
        if node.kind == "pass":
            return node_line(node) is None and getattr(node, "_ll_line", None) is None
        node = node[-1]
    return False


def restore_trailing_pass(ast) -> None:
    """A pass ending a block compiles to nothing, but its line entry lands on
    the next instruction: the jump closing the block (an except clause's jump
    out, a loop's jump back) or the POP_BLOCK ending a try body. A line entry
    on such an instruction, right after a statement list, is that pass (or a
    block CCP's build compiled away, such as "if __debug__:"): put it back."""
    from uncompyle6.semantics.pysource import SyntaxTree

    def visit(node):
        if isinstance(node, Token):
            return
        for i, child in enumerate(node):
            jump = child
            while not isinstance(jump, Token) and len(jump) == 1:
                jump = jump[0]  # jmp_abs and the like
            if (
                i
                and isinstance(jump, Token)
                # (CONTINUE: a branch's jump out threaded to its loop's top;
                # a continue statement is a stmt, not a bare token)
                and jump.kind in ("JUMP_FORWARD", "JUMP_ABSOLUTE", "JUMP_BACK", "POP_BLOCK", "CONTINUE")
                and getattr(jump, "_lineset", None) is not None
            ):
                prev = node[i - 1]
                if (
                    not isinstance(prev, Token)
                    and _is_list(prev)
                    and not _ends_in_lineless_pass(prev)
                ):
                    p = SyntaxTree("pass", [])
                    p._ll_line = jump._lineset
                    if not _pass_as_try_else(prev, p):
                        prev.append(SyntaxTree("stmt", [p]))
            visit(child)

    visit(ast)


def _pass_as_try_else(block, p) -> bool:
    """When block ends in a try/except, make p its else block ("try: ...
    except: ... else: pass" compiles as the try followed by pass does, and
    keeps a try/except/finally whole): whether it did."""
    from uncompyle6.semantics.pysource import SyntaxTree

    parent, node = None, block
    while not isinstance(node, Token) and len(node) and (
        _is_list(node) or node.kind in ("sstmt", "stmt")
    ):
        parent, node = node, node[-1]
    if parent is None or isinstance(node, Token) or node.kind != "try_except" or len(node) < 4:
        return False
    parent[-1] = SyntaxTree(
        "tryelsestmt", list(node[:4]) + [SyntaxTree("stmts", [SyntaxTree("stmt", [p])])]
    )
    return True


def _del_stmt(node):
    """node's delete statement (through wrappers), or None."""
    while not isinstance(node, Token) and node.kind in ("sstmt", "stmt") and len(node) == 1:
        node = node[0]
    kind = node.kind
    if kind in ("delete", "del_deref_stmt", "del_multi") or kind.startswith("DELETE_"):
        return node
    return None


def _single_stmt(node):
    """The one statement of a statement list (through wrappers), or None."""
    while not isinstance(node, Token):
        if node.kind in ("sstmt", "stmt") or _is_list(node):
            items = [c for c in node if not isinstance(c, Token)]
            if len(items) != 1:
                return None
            node = items[0]
        else:
            return node
    return None


def join_with_items(ast) -> None:
    """"with a as x, b as y:" compiles to nested withs, the inner one on the
    outer's line: render such a pair as one statement."""
    from uncompyle6.semantics.pysource import SyntaxTree

    def visit(node):
        if isinstance(node, Token):
            return
        for child in node:
            visit(child)
        for i, child in enumerate(node):
            if isinstance(child, Token):
                continue
            items = None
            if child.kind in ("with", "with_as") and len(child) > 3:
                inner = _single_stmt(child[3])
                if inner is not None and inner.kind in ("with", "with_as", "with_multi") \
                        and node_line(inner) in (None, node_line(child)):
                    head = SyntaxTree(child.kind, list(child[:3]))
                    if inner.kind == "with_multi":
                        items = [head] + list(inner[:-1]) + [inner[-1]]
                    else:
                        items = [head, SyntaxTree(inner.kind, list(inner[:3])), inner[3]]
            if items is not None:
                node[i] = SyntaxTree("with_multi", items)

    visit(ast)


def join_del_targets(ast) -> None:
    """"del a, b" compiles to one delete per target, and only the first starts
    the statement's line: a delete with no line entry continues the one
    before it."""
    from uncompyle6.semantics.pysource import SyntaxTree

    def visit(node):
        if isinstance(node, Token) or node.kind == "del_multi":
            return
        i = 1
        while i < len(node):
            prev, cur = _del_stmt(node[i - 1]) if not isinstance(node[i - 1], Token) or node[i - 1].kind.startswith("DELETE_") else None, None
            if not isinstance(node[i], Token) or node[i].kind.startswith("DELETE_"):
                cur = _del_stmt(node[i])
            if prev is not None and cur is not None and node_line(cur) is None:
                if prev.kind == "del_multi":
                    prev.append(cur)
                else:
                    multi = SyntaxTree("del_multi", [prev, cur])
                    node[i - 1] = multi
                del node[i]
                continue
            i += 1
        for child in node:
            visit(child)

    visit(ast)


def drop_implicit_return(walker, ast) -> None:
    """A function body's closing "return None" that has no line entry is the
    compiler's own: written out, it would get one. Drop it."""
    if not walker.line_mode or isinstance(ast, Token) or not len(ast):
        return
    last = ast[-1]
    # sstmt ::= return RETURN_LAST, as well as plain wrappers
    while last.kind in ("sstmt", "stmt") and (
        len(last) == 1 or (len(last) == 2 and last[1] == "RETURN_LAST")
    ):
        last = last[0]
    if isinstance(last, Token):
        return
    kind = last.kind
    if kind == "ifelsestmtr_noelse" or kind.startswith(
        ("ifelse", "ifelif", "elifelse", "ifstmt_else", "forelse", "whileelse", "while1else")
    ):
        # the end of a final if/else's (or loop's) else block is the body's
        # end too (for ifelsestmtr_noelse: the rest of the body, see
        # final_else)
        blocks = [
            c for c in last
            if not isinstance(c, Token) and not c.kind.startswith(("_come_from", "come_from"))
        ]
        if blocks:
            drop_implicit_return(walker, blocks[-1])
    elif kind == "return" and walker.is_return_none(last) and node_line(last) is None:
        del ast[-1]
    elif kind in LineLayout.BLOCK_PARTS or kind.endswith(("stmts", "stmts_opt", "suite")):
        drop_implicit_return(walker, last)


# "return A if c else B": Python 2.7's peephole optimizer turns its jump
# to the RETURN_VALUE into a RETURN_VALUE, giving the bytecode of "if c: return
# A" then "return B", which the grammar finds. Only the line table tells them
# apart: in the conditional expression neither return starts a statement.
MERGED_RETURN = "return_if_exp_lines"
MERGED_RETURN_TEMPLATE = ("%|return %p if %p else %p\n", (1, 27), (0, 27), (2, 28))
MERGED_VALUE = "if_exp_lines"
MERGED_VALUE_TEMPLATE = ("%p if %p else %p", (1, 27), (0, 27), (2, 28))

_GROUPS = ("sstmt", "stmt", "return_if_stmts", "returns", "return_stmts", "return_stmt",
           "_stmts", "stmts", "c_stmts", "l_stmts", "suite_stmts", "come_from_opt")


def _only_return(node):
    """The single return statement node holds (wrappers and come-froms
    aside), or None."""
    found = []

    def visit(n):
        kind = getattr(n, "kind", "")
        if kind in ("return", "return_if_stmt", MERGED_RETURN):
            found.append(n)
        elif kind in _GROUPS and not isinstance(n, Token):
            for c in n:
                visit(c)
        elif kind.startswith(("COME_FROM", "_come_froms", "RETURN_LAST")):
            pass
        else:
            found.append(None)

    visit(node)
    return found[0] if len(found) == 1 and found[0] is not None else None


def _value(ret):
    if ret.kind == MERGED_RETURN:
        # already merged: a conditional expression ("A if c else B if d
        # else C")
        from uncompyle6.semantics.pysource import SyntaxTree

        return SyntaxTree(MERGED_VALUE, list(ret))
    expr = ret[0]
    return expr[0] if expr == "return_expr" and len(expr) == 1 else expr


def _merged(cond, ret_a, ret_b):
    if ret_a is None or ret_b is None:
        return None
    # Every statement gets a line entry, even one sharing its line ((n, 0)):
    # a "return A" right after the test without one is the A of a
    # conditional expression. B may well start a later line (an entry for
    # the expression), and can only be its B then.
    if node_line(ret_a) is not None:
        return None
    from uncompyle6.semantics.pysource import SyntaxTree

    return SyntaxTree(MERGED_RETURN, [cond, _value(ret_a), _value(ret_b)])


def merge_conditional_returns(walker, node) -> None:
    """Under line layout, rewrite "if c: return A" + "return B" that were one
    "return A if c else B" (see MERGED_RETURN), throughout a function body.
    Innermost first, so that "return A if c else B if d else C" (if c:
    return A / if d: return B / return C) nests."""
    if not walker.line_mode or isinstance(node, Token):
        return
    walker.TABLE_DIRECT.setdefault(MERGED_RETURN, MERGED_RETURN_TEMPLATE)
    walker.TABLE_DIRECT.setdefault(MERGED_VALUE, MERGED_VALUE_TEMPLATE)
    from uncompyle6.semantics.consts import PRECEDENCE

    PRECEDENCE.setdefault(MERGED_VALUE, PRECEDENCE["if_exp"])
    for child in node:
        merge_conditional_returns(walker, child)
    i = len(node) - 1
    while i >= 0:
        child = node[i]
        if isinstance(child, Token):
            i -= 1
            continue
        inner = child
        while inner.kind in ("sstmt", "stmt") and len(inner) == 1:
            inner = inner[0]
        merged = None
        if inner in ("ifelsestmtr_noelse", "ifelsestmtr"):
            merged = _merged(inner[0], _only_return(inner[1]), _only_return(inner[-1]))
        if merged is not None:
            node[i] = merged
            i -= 1
            continue
        if i + 1 < len(node):
            # the if may be the last statement of a list before the return
            # ("returns ::= _stmts return")
            box, j = node, i
            while True:
                stmt = box[j]
                while stmt.kind in ("sstmt", "stmt") and len(stmt) == 1:
                    stmt = stmt[0]
                if stmt.kind.endswith("stmts") and len(stmt) and not isinstance(stmt, Token):
                    box, j = stmt, len(stmt) - 1
                    continue
                break
            if stmt == "ifstmt":
                merged = _merged(stmt[0], _only_return(stmt[1]), _only_return(node[i + 1]))
                if merged is not None:
                    box[j] = merged
                    del node[i + 1]
                    if box is node:
                        continue  # the merged one may merge with an if before
        i -= 1


def _last_offset(node):
    best = None
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, Token):
            off = _int_offset(n)
            if off is not None and (best is None or off > best):
                best = off
        elif n is not None:
            stack.extend(n)
    return best


def _jump_follows(node, raw) -> bool:
    """Whether an unconditional jump comes right after node's last
    instruction in the bytecode (the tree may not show it)."""
    end = _last_offset(node)
    if end is None or end >= len(raw):
        return False
    nxt = end + (3 if raw[end] >= 90 else 1)
    return nxt < len(raw) and raw[nxt] in (110, 113)  # JUMP_FORWARD, JUMP_ABSOLUTE


def _jumps_following(node, raw) -> int:
    """How many unconditional jumps come right after node's last
    instruction in the bytecode."""
    end = _last_offset(node)
    if end is None or end >= len(raw):
        return 0
    nxt, n = end + (3 if raw[end] >= 90 else 1), 0
    while nxt < len(raw) and raw[nxt] in (110, 113):  # JUMP_FORWARD, JUMP_ABSOLUTE
        n += 1
        nxt += 3
    return n


def _jumps(node) -> bool:
    """Whether node holds an unconditional jump: an if body's jump over its
    else, which the optimizer keeps when something jumps to it."""
    if isinstance(node, Token):
        return node.kind.startswith(("JUMP_FORWARD", "JUMP_ABSOLUTE", "JUMP_BACK"))
    if node.kind.startswith(("for", "while", "if", "elif", "try", "with", "except")):
        return False  # its own jumps, not this block's
    if "expr" in node.kind or node.kind.startswith(("list_", "lc_", "comp_", "set_comp", "dict_comp")):
        return False  # an expression's (a list comprehension's loop)
    return any(_jumps(c) for c in node)


def flatten_returning_else(walker, ast, code) -> None:
    """Under line layout, turn "if c: <ends in return> else: rest" into the if
    followed by rest, throughout a function body.

    After a return the optimizer drops the jump over the else block, so both
    compile alike, but "else:" takes a line the source may not have had (it
    often had "elif" there). A function whose closing "return None" is dead
    ended in a compound statement, though: fix_final_else, run again on the
    flattened body, puts the last such if's else back.
    """
    if not walker.line_mode:
        return
    from uncompyle6.semantics.final_else import (
        TEMPLATES, fix_final_else, is_compound, last_else_split,
    )
    raw = bytearray(code.co_code)
    from uncompyle6.semantics.pysource import SyntaxTree

    def is_list(node):
        kind = node.kind
        return kind in LineLayout.BLOCK_PARTS or kind.endswith(("stmts", "stmts_opt", "suite"))

    def statements(node):
        """A block's statement nodes, through list nodes."""
        if isinstance(node, Token):
            return []
        if is_list(node) and node.kind not in ("sstmt", "stmt"):
            out = []
            for child in node:
                out.extend(statements(child))
            return out
        return [node]

    def child_ends(node, i, ends):
        """How many blocks that close with a jump end where node's child i
        ends: an if's body ends in its jump (over the else, or to the if's
        end); a list's last statement ends where the list does."""
        child = node[i]
        rest = [
            c for c in node[i + 1:]
            if not isinstance(c, Token)
            and not c.kind.lower().lstrip("_").startswith(("come_from", "jmp", "jump"))
        ]
        kind = node.kind
        if kind == "_ifstmts_jump":
            return ends  # the if's body (ifstmt counted its jump)
        if (
            (kind == "for_block" or (kind.startswith("while") and i > 0))
            and not rest and is_list(child)
        ):
            return 1  # a loop's body ends in its jump back
        if kind.startswith(("if", "elif")):
            if i == 0:
                return 0  # the test
            if rest:
                return 1  # a then body before an else
            # (an if/elif chain's last child is the chain's rest, counting
            # its own jump; a lone elif's body ends in its jump, as an if's)
            has_else = (
                ("else" in kind and not kind.endswith("noelse"))
                or kind.startswith(("ifelif", "elifelif"))
            )
            return ends if has_else else ends + 1
        if is_list(node) or kind in _GROUPS or kind in ("else_suite", "else_suitec"):
            return 0 if rest else ends
        return 0

    def visit(node, then_jump=False, ends=0):
        """then_jump: an unconditional jump follows node's last statement (an
        enclosing if's jump over its else, a loop's jump back). Flattening an
        if/else there would let the optimizer drop that jump: the if's own
        jump over the else targets it, which is what keeps it."""
        if isinstance(node, Token):
            return
        i = 0
        while i < len(node):
            child = node[i]
            if isinstance(child, Token):
                i += 1
                continue
            following = node[i + 1] if i + 1 < len(node) else None
            child_then_jump = (
                _jumps(following) if isinstance(following, Token)
                else then_jump if following is None
                else False
            ) or _jump_follows(child, raw)
            inner = child
            while inner.kind in ("sstmt", "stmt") and len(inner) == 1:
                inner = inner[0]
            if (
                inner.kind in ("ifelsestmtr", "ifelsestmtr_noelse")
                and is_list(node)
                and not any(_jumps(c) for c in inner[1:-1])
            ):
                flat = SyntaxTree("ifstmt", [inner[0], inner[1]])
                items = [flat] + statements(inner[-1])
                if child_then_jump:
                    # the jump stays only as the end of an if/else: give the
                    # else to the last returning if of the run instead, if
                    # that is a later one
                    found = last_else_split(items, allow_compound=True)
                    if found is None or found[0] == 0:
                        visit(child, child_then_jump, child_ends(node, i, ends))
                        i += 1
                        continue
                    k, new = found
                    items = items[:k] + [new]
                    walker.TABLE_DIRECT.update(TEMPLATES)
                node[i:i + 1] = items
                visit(flat)
                i += 1
                continue
            visit(child, child_then_jump, child_ends(node, i, ends))
            i += 1
        # After a return the optimizer drops the first jump unless something
        # jumps to it: of the jumps closing the blocks that end there, one
        # goes, but none when the return ends an if's else (the then block's
        # own jump, dropped, targeted it). As many jumps as blocks ending
        # there, then: the statements ending there were an if's else block.
        if (
            is_list(node)
            and node.kind not in ("sstmt", "stmt")
            and all(not isinstance(c, Token) for c in node)
        ):
            items = statements(node)
            n_jumps = _jumps_following(items[-1], raw) if items else 0
            if n_jumps and n_jumps >= ends:
                found = last_else_split(items, allow_compound=True)
                if found is not None:
                    k, new = found
                    node[:] = items[:k] + [new]
                    walker.TABLE_DIRECT.update(TEMPLATES)

    visit(ast)
    # the function's own statements in one list, for fix_final_else
    ast[:] = statements(ast) if ast.kind == "stmts" else list(ast)
    def else_fits(if_node, rest):
        """Whether a line is free for "else:" between the if's block and
        rest (unknown lines: assume so)."""
        then_end = _max_line(if_node[1] if if_node.kind.startswith("if") else if_node, None)
        start = node_line(rest[0]) if rest else None
        if not then_end or start is None or start > then_end + 1:
            return True
        # "else: <statement>" on one line
        return start > then_end and len(rest) == 1 and not is_compound(rest[0])

    fix_final_else(walker, ast, code, allow_compound=True, fits=else_fits)
    from uncompyle6.semantics.final_else import chain_elifs
    chain_elifs(walker, ast)


class LineLayout:
    """Mixed into SourceWalker: line tracking and placement.

    The walker writes into self.f, which traverse() swaps for a scratch buffer
    whose text is written back in place. Each buffer has its line state in
    self.params["ll"]: the line it starts on, the newlines written into it,
    whether it is at the start of a line, the last character and the
    indentation of the line being written. traverse(share=True) renders a
    nested scope into the same buffer, with the same state.
    """

    @property
    def _ll(self) -> dict:
        ll = self.params.get("ll")
        if ll is None:
            # the output itself
            ll = self.params["ll"] = {"line0": 1, "nl": 0, "bol": True}
        return ll

    def new_buffer_state(self, bol: bool) -> dict:
        """State for a traverse() buffer whose text goes where the next
        character of this one would."""
        ll = self._ll
        pending = self.pending_newlines
        if self.line_mode and not ll.get("placed"):
            pending = min(pending, 1)
        return {"line0": self.written_line() + pending, "nl": 0, "bol": bol}

    def written_line(self) -> int:
        """The line the next character goes on, before pending newlines."""
        ll = self._ll
        return ll["line0"] + ll["nl"]

    def current_line(self) -> int:
        return self.written_line() + self.pending_newlines

    def _note_written(self, text: str) -> None:
        if not text:
            return
        ll = self._ll
        ll["nl"] += text.count("\n")
        stripped = text.rstrip(" \t")
        if stripped:
            ll["last"] = stripped[-1]
        if "\n" in text:
            ll["line_indent"] = None
        ll["bol"] = text.endswith("\n")

    def _at_line_start(self) -> bool:
        return self.pending_newlines > 0 or self._ll["bol"]

    def n_with_multi(self, node):
        """"with a as x, b as y:": each item a with's head, then the body."""
        self.template_engine(("%|with ",), node)
        for k, item in enumerate(node[:-1]):
            if k:
                self.write(", ")
            self.preorder(item[0])
            if item.kind == "with_as":
                self.write(" as ")
                self.preorder(item[2])
        self.println(":")
        self.indent_more()
        self.preorder(node[-1])
        self.indent_less()
        self.prune()

    def n_dead_return(self, node):
        """A "return" the optimizer removed after another (its line remains)."""
        self.template_engine(("%|return\n",), node)
        self.prune()

    def n_if0_ref(self, node):
        """"if 0: x": a reference to a free variable the compiler dropped as
        dead code (it still makes the variable free)."""
        self.template_engine(("%|if 0: " + ", ".join(node._names) + "\n",), node)
        self.prune()

    def n_if0_yield(self, node):
        """"if 0: yield": a generator whose only yield is dead code."""
        self.template_engine(("%|if 0:\n",), node)
        self.indent_more()
        self.write(self.indent, "yield None" if getattr(node, "_yield_none", False) else "yield")
        self.println()
        self.indent_less()
        self.prune()

    def n_del_multi(self, node):
        """"del a, b, ...": the targets, each rendered as its own del."""
        # placed first, so that each target renders from the right line
        self.template_engine(("%|del ",), node)
        for k, item in enumerate(node):
            if k:
                self.write(", ")
            text = self.traverse(item, indent="").strip()
            self.write(text[4:] if text.startswith("del ") else text)
        self.println()
        self.prune()

    def _pass_line(self, node):
        """pass compiles to nothing, so its line entry lands on the next
        instruction: when that is the jump closing its block (an except
        clause's jump out, a loop's jump back), the jump's line is pass's.
        When that jump has none, pass shares the line before (the header's,
        "if c: pass")."""
        t = self._pass_next_jump(node)
        if t is None:
            return None
        line = getattr(t, "_lineset", None)
        if line is None and self._ll.get("last") == ":":
            return self.written_line()
        return line

    def _pass_next_jump(self, node):
        """The jump closing pass's block, if pass is the last thing in it."""
        child = node
        for anc in reversed(self._ancestors):
            if anc is node:
                continue
            idx = next((k for k, c in enumerate(anc) if c is child), None)
            if idx is None:
                return None
            if idx + 1 < len(anc):
                nxt = anc[idx + 1]
                t = nxt if isinstance(nxt, Token) else first_token(nxt)
                if isinstance(t, Token) and t.kind.startswith(("JUMP_", "CONTINUE")):
                    return t
                return None
            child = anc
        return None

    def place_statement(self, node, compound: bool, line=None) -> bool:
        """Before a statement's indentation: put it on node's line.

        Returns True when the statement was joined onto the line before, so
        the caller writes a separator, not the indentation.
        """
        if not self.line_mode:
            return False
        if line is None:
            line = getattr(node, "_ll_line", None) or node_line(node)
        if line is None and getattr(node, "kind", None) == "pass":
            line = self._pass_line(node)
        if getattr(node, "kind", "").startswith(self.COMPOUND_PREFIXES):
            # The def/class line has no entry of its own when what is
            # evaluated first (a default, a base) starts on a later line;
            # the code object keeps it.
            first = _code_firstlineno(node)
            if first is not None and (line is None or first < line):
                line = first
        if os.environ.get("LL_DEBUG"):
            import sys
            t = first_token(node)
            sys.stderr.write("place %s line=%s written=%s pending=%s first=%s@%s\n" % (
                getattr(node, "kind", node), line, self.written_line(), self.pending_newlines,
                getattr(t, "kind", None), getattr(t, "offset", None)))
        ll = self._ll
        ll["placed"] = True
        if line is None:
            return False
        written = self.written_line()
        # the first line a statement can start on without joining: this one
        # if nothing is on it yet, else the next
        first_free = written if ll["bol"] else written + 1
        if line >= first_free:
            if self._at_line_start():
                self.pending_newlines = line - written
            return False
        if line == written and self.pending_newlines and not compound:
            # Join onto the last line: after a header's ":", one level in,
            # or after a simple statement at this same level.
            last = ll.get("last")
            line_indent = ll.get("line_indent")
            if line_indent is None:
                return False
            if last == ":" and len(self.indent) > len(line_indent):
                if not self._block_fits_line(node, line):
                    return False
                sep = " "
            elif last != ":" and self.indent == line_indent:
                sep = "; "
            else:
                return False
            self.pending_newlines = 0
            ll["placed"] = False
            self._raw_write(sep)
            ll["line_indent"] = self.indent
            return True
        return False

    # Definitions and decorators: compound (a body follows, which the
    # function and class builders write, not the template) or line-starting.
    COMPOUND_PREFIXES = ("function_def", "funcdef", "mkfuncdeco", "classdef")

    # Nodes that only group a block's statements (not a statement's header).
    BLOCK_PARTS = frozenset(
        ("returns", "return_stmts", "sstmt", "stmt", "lstmt", "cstmt",
         "else_suite", "else_suitel", "else_suitec", "lastl_stmt", "lastc_stmt")
    )

    def _block_fits_line(self, node, line) -> bool:
        """Whether nothing else in node's block starts on a line after line:
        the condition for writing the block after its header's ":". If not,
        the header was placed late; a new line keeps the source valid."""
        block = None
        for anc in reversed(getattr(self, "_ancestors", [])):
            if anc is node:
                continue
            kind = getattr(anc, "kind", "")
            if kind in self.BLOCK_PARTS or kind.endswith(("stmts", "stmts_opt", "suite")):
                block = anc
            elif block is not None:
                break
            else:
                return True  # node is its block (an if body that is only pass)
        if block is None:
            return True
        return _max_line(block, node) <= line

    def write_indent(self, node=None, compound: bool = True) -> None:
        """Write a statement's indentation, placing it on node's line first."""
        if not self.line_mode:
            self.write(self.indent)
            return
        if getattr(node, "kind", "").startswith(self.COMPOUND_PREFIXES):
            compound = True
        ll = self._ll
        elif_next = ll.pop("elif_next", False)
        if ll.get("globals"):
            # A function's global declaration (no bytecode; it holds for the
            # whole function wherever it is): before the first statement with
            # a free line before it, or in front of the first simple one.
            decl = ll["globals"][1]
            line = node_line(node) if node is not None else None
            first_free = self.written_line() + (0 if ll["bol"] else 1)
            if line is None or line - 1 >= first_free:
                del ll["globals"]
                if line is not None:
                    self.place_statement(None, True, line=line - 1)
                self._raw_write(self.indent + decl)
                self.println()
            elif not (compound or elif_next):
                del ll["globals"]
                if not self.place_statement(node, compound):
                    self._raw_write(self.indent)
                self._raw_write(decl + "; ")
                ll["line_indent"] = self.indent
                return
        if node is not None and self.place_statement(node, compound or elif_next):
            return
        self._raw_write(self.indent + ("el" if elif_next else ""))
        ll["line_indent"] = self.indent

    ELSE_BLOCK = "%|else:\n%+%c%-"

    def elif_form(self, fmt: str, entry, startnode) -> str:
        """An if statement's template, with "else:" and a block holding just an
        if statement turned into "elif" (write_indent writes the "el").

        Both compile alike but for line numbers: the nested if needs a line
        of its own after the else:, which the original may not have left.
        """
        kind = getattr(startnode, "kind", "")
        if not (kind.startswith(("if", "elif")) and fmt.count(self.ELSE_BLOCK) == 1):
            return fmt
        tail = fmt[fmt.index(self.ELSE_BLOCK) + len(self.ELSE_BLOCK):]
        if "%c" in tail or "%C" in tail:
            return fmt        # the else block is not the last argument
        index = entry[-1][0] if isinstance(entry[-1], tuple) else entry[-1]
        try:
            block = startnode[index]
        except (IndexError, TypeError):
            return fmt
        inner = block
        while (
            not isinstance(inner, Token)
            and len(inner) == 1
            and (inner.kind in self.BLOCK_PARTS
                 or inner.kind.endswith(("stmts", "stmts_opt", "suite", "suitel", "suitec")))
        ):
            inner = inner[0]
        if os.environ.get("LL_DEBUG"):
            import sys
            sys.stderr.write("elif? %s block=%s inner=%s\n" % (kind, block.kind, inner.kind))
        if inner is block or not inner.kind.startswith("if") or inner == "ifelsestmtr_noelse":
            return fmt
        self._elif_block = block
        return fmt.replace(self.ELSE_BLOCK, "%c")

    # Nodes that, starting a line of their own, become statements of their
    # own (their handlers place them) rather than continuation lines.
    STATEMENT_PARTS = frozenset(("import_cont", "imports_cont"))

    def _late_operator(self, node):
        """(first token, its line) when node, a binary operation, starts on a
        recorded line that code inside its left operand starts before: the
        line is this operator's (Python 2 gives a chained operation its later
        operator's line), so the operand starts earlier."""
        if self._at_line_start():
            return None
        t = first_token(node)
        line = getattr(t, "_lineset", None)
        if line is None or line <= self.written_line():
            return None
        inner = _min_code_line(node[0])
        if inner is None or inner >= line:
            return None
        return t, line

    def continue_to_line(self, line) -> None:
        """Mid-statement: go to line, if it is later."""
        n = line - self.written_line()
        if n > 0 and not self._at_line_start():
            self._raw_write(" \\\n" * n + self.indent + "    ")

    def continue_to(self, node) -> None:
        """Mid-statement: if node starts a later recorded line, go there."""
        if not self.line_mode or self._at_line_start():
            return
        kind = getattr(node, "kind", None)
        if kind in self.STATEMENT_PARTS:
            return
        if kind is not None and kind.startswith("mkfunc"):
            # a def's header: its defaults place themselves (make_function2)
            return
        if kind is not None and kind.startswith(("mklambda", "lambda_body")):
            # the lambda keyword's line, which only the code object records
            # (its defaults, evaluated first, place themselves)
            line = _code_firstlineno(node)
        else:
            line = node_line(node)
        if line is None:
            return
        spine = node
        while not isinstance(spine, Token) and hasattr(spine, "kind") and len(spine):
            if spine.kind == "bin_op" and self._late_operator(spine) is not None:
                return  # the line is a later operator's (n_bin_op)
            if spine.kind.startswith("if_exp") and spine.kind != "if_exp_lines":
                # evaluated first, the test's line is not the body's, which
                # comes first: the parts place themselves
                return
            spine = spine[0]
        n = line - self.written_line()
        if n > 0 and os.environ.get("LL_DEBUG"):
            import sys, traceback
            sys.stderr.write("continue %s to %s from %s\n" % (getattr(node, "kind", node), line, self.written_line()))
            if os.environ.get("LL_DEBUG") == "2":
                traceback.print_stack(limit=8)
        if n > 0:
            self._raw_write(" \\\n" * n + self.indent + "    ")

    def pp_tuple_lines(self, tup, lines) -> None:
        """A tuple constant on the lines it spanned: its first item on the
        first, and some item starting each of the others. Each first item on a
        line had a line entry before the tuple was folded, all of which the
        folding moved to its one instruction (see set_points)."""
        from uncompyle6.util import better_repr

        items = [better_repr(x, self.version, self.FUTURE_UNICODE_LITERALS) for x in tup]
        n, k = len(items), len(lines)
        breaks = {}
        if k > 1 and n >= k:
            # spread the k - 1 breaks over the items, in order
            for i in range(1, k):
                breaks[(i * n) // k] = lines[i]
        self.write("(")
        for i, text in enumerate(items):
            if i:
                self.write(",")
                if i in breaks and breaks[i] > self.written_line():
                    self._raw_write("\n" * (breaks[i] - self.written_line()) + self.indent + "    ")
                else:
                    self.write(" ")
            self.write(text)
        if n == 1:
            self.write(",")
        self.write(")")

    def folded_lines(self, parts, lines) -> None:
        """A folded constant's expression (unfold) on the lines it spanned:
        breaks before operands, as pp_tuple_lines does before items."""
        operands = [i for i, (is_operand, _) in enumerate(parts) if is_operand]
        n, k = len(operands), len(lines)
        breaks = {}
        if 1 < k <= n:
            for i in range(1, k):
                breaks[operands[(i * n) // k]] = lines[i]
        self.write("(")
        for i, (_, text) in enumerate(parts):
            if i in breaks and breaks[i] > self.written_line():
                self._raw_write("\n" * (breaks[i] - self.written_line()) + self.indent + "    ")
            self.write(text)
        self.write(")")

    def _raw_write(self, text: str) -> None:
        """Write text as is: no newline buffering."""
        if self.pending_newlines:
            self._flush_pending()
        self.f.write(text)
        self._note_written(text)

    def _flush_pending(self) -> None:
        n = self.pending_newlines
        ll = self._ll
        if self.line_mode and not ll.get("placed"):
            # Blank lines the decompiler wants (between definitions, say) are
            # not the original's: a placed statement pads to its own line.
            n = min(n, 1)
        ll["placed"] = False
        self.pending_newlines = 0
        self.f.write("\n" * n)
        self._note_written("\n" * n)


def docstring_literal(docstring, unicode_literals: bool = False) -> str:
    """A triple-quoted literal whose value is exactly docstring.

    Newlines stay real newlines (so the literal spans as many lines as the
    original's did, when that was written the usual way); everything that
    could change the value or end the literal is escaped.
    """
    from xdis.cross_types import UnicodeForPython3

    if isinstance(docstring, UnicodeForPython3):
        text, is_unicode = docstring.value.decode("utf-8", "surrogatepass"), True
    elif isinstance(docstring, bytes):
        text, is_unicode = docstring.decode("latin-1"), False
    else:
        # A Python 2 str that decoded as UTF-8: its bytes are the UTF-8.
        text = str(docstring).encode("utf-8", "surrogatepass").decode("latin-1")
        is_unicode = False
    out = []
    for c in text:
        o = ord(c)
        if c == "\n":
            out.append("\n")
        elif c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif c == "\t":
            out.append("\\t")
        elif c == "\r":
            out.append("\\r")
        elif 32 <= o < 127:
            out.append(c)
        elif o < 256:
            out.append("\\x%02x" % o)
        elif o < 0x10000:
            out.append("\\u%04x" % o)
        else:
            out.append("\\U%08x" % o)
    if unicode_literals:
        prefix = "" if is_unicode else "b"
    else:
        prefix = "u" if is_unicode else ""
    return '%s"""%s"""' % (prefix, "".join(out))
