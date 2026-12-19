#  Copyright (c) 2015-2021 2024 by Rocky Bernstein
#  Copyright (c) 2000-2002 by hartmut Goebel <h.goebel@crazy-compilers.com>
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program.  If not, see <http://www.gnu.org/licenses/>.
"""
All the crazy things we have to do to handle Python functions in Python before 3.0.
The saga of changes continues in 3.0 and above and in other files.
"""

from itertools import zip_longest

from xdis import code_has_star_arg, code_has_star_star_arg, iscode

from uncompyle6.parser import ParserError as ParserError2
from uncompyle6.scanner import Code
from uncompyle6.semantics.final_else import fix_final_else
from uncompyle6.semantics.linelayout import (
    node_line,
    flatten_returning_else,
    drop_implicit_return,
    merge_conditional_returns,
)
from uncompyle6.semantics.explicit_none import first_explicit_none
from uncompyle6.semantics.helper import (
    find_all_globals,
    find_globals_and_nonlocals,
    find_none,
    print_docstring,
)
from uncompyle6.semantics.parser_error import ParserError


def _raw(b) -> bytes:
    return b.encode("latin-1") if isinstance(b, str) else bytes(b)


def _unused_freevars(code):
    """co_freevars the code never loads, stores or passes on."""
    raw = _raw(code.co_code)
    ncell = len(code.co_cellvars)
    used = set()
    i = 0
    # LOAD_CLOSURE, LOAD_DEREF, STORE_DEREF
    deref = {135, 136, 137}
    while i < len(raw):
        op = raw[i]
        if op >= 90:
            if op in deref:
                used.add(raw[i + 1] | (raw[i + 2] << 8))
            i += 3
        else:
            i += 1
    return [v for n, v in enumerate(code.co_freevars) if ncell + n not in used]


def make_function2(self, node, is_lambda, nested=1, code_node=None):
    """
    Dump function definition, doc string, and function body.
    This code is specialied for Python 2.
    """

    def build_param(ast, name, default):
        """build parameters:
        - handle defaults
        - handle format tuple parameters
        """
        # if formal parameter is a tuple, the parameter name
        # starts with a dot (eg. '.1', '.2')
        if name.startswith("."):
            # replace the name with the tuple-string
            name = self.get_tuple_parameter(ast, name)
            pass

        if default:
            value = self.traverse(default, indent="")
            result = "%s=%s" % (name, value)
            if result[-2:] == "= ":  # default was 'LOAD_CONST None'
                result += "None"
            return result
        else:
            return name

    # MAKE_FUNCTION_... or MAKE_CLOSURE_...
    assert node[-1].kind.startswith("MAKE_")

    args_node = node[-1]
    if isinstance(args_node.attr, tuple):
        # positional args are after kwargs
        defparams = node[1 : args_node.attr[0] + 1]
        pos_args, kw_args, annotate_argc = args_node.attr
    else:
        defparams = node[: args_node.attr]
        kw_args = 0
        pass

    lambda_index = None

    if lambda_index and is_lambda and iscode(node[lambda_index].attr):
        assert node[lambda_index].kind == "LOAD_LAMBDA"
        code = node[lambda_index].attr
    else:
        code = code_node.attr

    assert iscode(code)
    code = Code(code, self.scanner, self.currentclass)

    # add defaults values to parameter names
    argc = code.co_argcount
    paramnames = list(code.co_varnames[:argc])

    # defaults are for last n parameters, thus reverse
    paramnames.reverse()
    defparams.reverse()

    try:
        ast = self.build_ast(
            code._tokens,
            code._customize,
            code,
            is_lambda=is_lambda,
            noneInNames=("None" in code.co_names),
        )
    except (ParserError, ParserError2) as p:
        self.write(str(p))
        if not self.tolerate_errors:
            self.ERROR = p
        return

    kw_pairs = 0
    indent = self.indent

    # build parameters
    pairs = list(zip_longest(paramnames, defparams, fillvalue=None))
    pairs.reverse()  # back to correct order
    if self.line_mode:
        # Written in order, each default where its line entry puts it: render
        # a default only once the text before it is written, so that its own
        # continuation lines count from the right place.
        params = None
    else:
        params = [build_param(ast, name, default) for name, default in pairs]

    star = None
    if code_has_star_arg(code):
        star = "*%s" % code.co_varnames[argc]
        if params is not None:
            params.append(star)
        argc += 1

    def write_params():
        for k, (name, default) in enumerate(pairs):
            if k:
                self.write(",")
            line = node_line(default) if default else None
            n = line - self.written_line() if line is not None else 0
            if n > 0:
                # inside a def's parentheses a newline will do; a lambda
                # has none
                brk = " \\\n" if is_lambda else "\n"
                self.write(brk * n + self.indent + "    ")
            elif k:
                self.write(" ")
            self.write(build_param(ast, name, default))
        if star:
            self.write(", " if pairs else "", star)

    # dump parameter list (with default values)
    if is_lambda:
        if params is None:
            self.write("lambda ")
            write_params()
        else:
            self.write("lambda ", ", ".join(params))
        # If the last statement is None (which is the
        # same thing as "return None" in a lambda) and the
        # next to last statement is a "yield". Then we want to
        # drop the (return) None since that was just put there
        # to have something to after the yield finishes.
        # FIXME: this is a bit hoaky and not general
        if (
            len(ast) > 1
            and self.traverse(ast[-1]) == "None"
            and self.traverse(ast[-2]).strip().startswith("yield")
        ):
            del ast[-1]
            # Now pick out the expr part of the last statement
            ast_expr = ast[-1]
            while ast_expr.kind != "expr":
                ast_expr = ast_expr[0]
            ast[-1] = ast_expr
            pass
    elif params is None:
        self.write("(")
        write_params()
    else:
        self.write("(", ", ".join(params))

    if kw_args > 0:
        if not (4 & code.co_flags):
            if argc > 0:
                self.write(", *, ")
            else:
                self.write("*, ")
            pass
        else:
            self.write(", ")

        for n in node:
            if n == "pos_arg":
                continue
            else:
                self.preorder(n)
            break
        pass

    if code_has_star_star_arg(code):
        if argc > 0:
            self.write(", ")
        self.write("**%s" % code.co_varnames[argc + kw_pairs])

    # A body that was only a docstring, which CCP's build strips (as -OO
    # does): no instruction but the implicit return, and no line entry, which
    # no other body (pass, return) reproduces under a decorator.
    stripped_doc = (
        self.line_mode
        and not is_lambda
        and not code.co_lnotab
        and _raw(code.co_code) == b"d\x00\x00S"
        and code.co_consts[:1] == (None,)
    )
    if is_lambda:
        self.write(": ")
    elif stripped_doc:
        self.write('): ""')
        self.println()
        return
    else:
        self.println("):")

    if (
        len(code.co_consts) > 0 and code.co_consts[0] is not None and not is_lambda
    ):  # ugly
        # docstring exists, dump it
        print_docstring(self, indent, code.co_consts[0])

    if not is_lambda:
        assert ast == "stmts"

    all_globals = find_all_globals(ast, set())

    globals, nonlocals = find_globals_and_nonlocals(
        ast, set(), set(), code, self.version
    )

    # Python 2 doesn't support the "nonlocal" statement
    assert self.version >= (3, 0) or not nonlocals

    if not code.co_flags & 0x1 and not is_lambda:
        # unoptimized (a bare exec, an import *): a global it does not
        # declare is loaded by LOAD_NAME, so each LOAD_GLOBAL was declared
        from uncompyle6.parsers.treenode import SyntaxTree as _Node

        def loaded_globals(node):
            for n in node:
                if isinstance(n, _Node):
                    loaded_globals(n)
                elif getattr(n, "kind", None) == "LOAD_GLOBAL":
                    globals.add(n.pattr)

        loaded_globals(ast)

    if self.line_mode:
        # No bytecode, so no line of its own: written with the first statement
        # (linelayout.write_indent).
        names = sorted((all_globals & self.mod_globs) | globals)
        if names:
            self._ll["globals"] = (self.indent, "global " + ", ".join(names))
    else:
        for g in sorted((all_globals & self.mod_globs) | globals):
            self.println(self.indent, "global ", g)
    self.mod_globs -= all_globals
    if (
        self.line_mode
        and code.co_flags & 0x20
        and _raw(code.co_code) == b"d\x00\x00S"
        and code.co_lnotab
    ):
        # A generator with no yield: "if 0: yield", whose dead block the
        # compiler drops (the yield still makes it a generator); the if's
        # line is the only line entry.
        from uncompyle6.semantics.pysource import SyntaxTree as _Tree

        marker = _Tree("if0_yield", [])
        tab = code.co_lnotab
        tab = tab.encode("latin-1") if isinstance(tab, str) else bytes(tab)
        marker._ll_line = code.co_firstlineno + tab[1]
        marker._yield_none = "None" in code.co_names
        ast[:] = [_Tree("stmt", [marker])]
    fix_final_else(self, ast, code)
    merge_conditional_returns(self, ast)
    flatten_returning_else(self, ast, code)
    drop_implicit_return(self, ast)
    if self.line_mode and self.version[:2] == (2, 7) and ast == "stmts":
        # A line entry past the code's end: a "return" after the last one,
        # which the optimizer removed (RETURN_VALUE, LOAD_CONST, RETURN_VALUE)
        from uncompyle6.semantics.linelayout import set_points

        raw = _raw(code.co_code)
        pts = set_points(code)
        if len(pts) > 1 and pts[-1][0] == len(raw) and raw[-1:] == b"S":
            from uncompyle6.semantics.pysource import SyntaxTree as _Tree

            marker = _Tree("dead_return", [])
            marker._ll_line = pts[-1][1][-1]
            ast.append(_Tree("sstmt", [_Tree("stmt", [marker])]))
    if self.version[:2] == (2, 7) and code.co_freevars and ast == "stmts":
        # A free variable the code never uses: only a reference the compiler
        # dropped as dead code ("if 0: dummy(x)") made it one
        unused = _unused_freevars(code)
        if unused:
            from uncompyle6.semantics.pysource import SyntaxTree as _Tree

            # it takes the place of the pass or bare return ending the body
            # (the implicit return's line is the if's), or comes last
            def tokens_of(node):
                if hasattr(node, "pattr"):
                    yield node
                else:
                    for c in node:
                        yield from tokens_of(c)

            def bare(node):
                # pass, or "return" / "return None"
                return node.kind in ("pass", "dead_return") or all(
                    t.kind in ("RETURN_VALUE", "RETURN_LAST", "RETURN_END_IF")
                    or (t.kind == "LOAD_CONST" and t.pattr is None)
                    for t in tokens_of(node)
                )

            holder = ast
            while len(holder) and not hasattr(holder[-1], "pattr") and holder[-1].kind in (
                "stmts", "_stmts"
            ):
                holder = holder[-1]
            last = holder[-1] if len(holder) else None
            inner = last
            while inner is not None and not hasattr(inner, "pattr") and inner.kind in ("sstmt", "stmt"):
                inner = inner[0]
            marker = _Tree("if0_ref", [])
            marker._names = unused
            if (
                inner is not None and not hasattr(inner, "pattr")
                and inner.kind in ("pass", "return", "return_stmt", "dead_return")
                and bare(inner)
            ):
                line = getattr(inner, "_ll_line", None)
                if line is None and inner.kind != "dead_return":
                    from uncompyle6.semantics.linelayout import node_line as _line_of

                    line = _line_of(inner)
                if line is not None:
                    marker._ll_line = line
                holder[-1] = _Tree("sstmt", [_Tree("stmt", [marker])])
            else:
                ast.append(_Tree("sstmt", [_Tree("stmt", [marker])]))
    has_none = "None" in code.co_names
    # In a Python 2 generator "return None" is a SyntaxError: keep it bare there.
    rn = has_none and not find_none(ast) and not code.co_flags & 0x20
    if self.version[:2] == (2, 7):
        # 2.7: exactly the return (or yield) whose None co_names shows was
        # written out ("return None" cannot be in a generator)
        first = first_explicit_none(code, self.version, self.is_pypy)
        rn = frozenset([first] if first is not None else [])
    self.gen_source(
        ast, code.co_name, code._customize, is_lambda=is_lambda, returnNone=rn
    )
    if self.line_mode and self._ll.get("globals"):
        # no statement took it: after the body
        body_indent, decl = self._ll.pop("globals")
        self._raw_write(body_indent + decl)
        self.println()

    code._tokens = None  # save memory
    code._customize = None  # save memory
