#  Copyright (c) 2016-2020, 2023-2024 Rocky Bernstein
#  Copyright (c) 2005 by Dan Pascu <dan@windowmaker.org>
#  Copyright (c) 2000-2002 by hartmut Goebel <hartmut@goebel.noris.de>

from spark_parser import DEFAULT_DEBUG as PARSER_DEFAULT_DEBUG
from xdis import next_offset

from uncompyle6.parsers.treenode import SyntaxTree
from uncompyle6.parser import PythonParserSingle, nop_func
from uncompyle6.parsers.parse2 import Python2Parser
from uncompyle6.parsers.reducecheck import (
    aug_assign1_check,
    except_handler,
    for_block_check,
    ifelsestmt,
    or_check,
    tryelsestmt,
)


class Python27Parser(Python2Parser):
    def __init__(self, debug_parser=PARSER_DEFAULT_DEBUG):
        super(Python27Parser, self).__init__(debug_parser)
        self.customized = {}

    def p_comprehension27(self, args):
        """
        list_for  ::= expr for_iter store list_iter JUMP_BACK
        list_comp ::= BUILD_LIST_0 list_iter
        lc_body   ::= expr LIST_APPEND
        for_iter  ::= GET_ITER COME_FROM FOR_ITER

        stmt ::= set_comp_func


        # Dictionary and set comprehensions were added in Python 2.7
        expr      ::= dict_comp
        dict_comp ::= LOAD_DICTCOMP MAKE_FUNCTION_0 expr GET_ITER CALL_FUNCTION_1

        stmt           ::= dict_comp_func

        dict_comp_func ::= BUILD_MAP_0 LOAD_FAST FOR_ITER store
                           comp_iter JUMP_BACK ending_return

        set_comp_func ::= BUILD_SET_0 LOAD_FAST FOR_ITER store comp_iter
                          JUMP_BACK ending_return

        comp_iter     ::= comp_if_not
        comp_if_not   ::= expr jmp_true comp_iter

        comp_body ::= dict_comp_body
        comp_body ::= set_comp_body
        comp_for ::= expr for_iter store comp_iter JUMP_BACK

        dict_comp_body ::= expr expr MAP_ADD
        set_comp_body ::= expr SET_ADD

        # See also common Python p_list_comprehension
        """

    def p_try27(self, args):
        """
        # If the last except is a "raise" we might not have a final COME_FROM
        # FIXME: need a check on this rule since this accepts try_except when
        # we shouldn't
        try_except      ::= SETUP_EXCEPT suite_stmts_opt POP_BLOCK
                            except_handler

        tryfinallystmt ::= SETUP_FINALLY suite_stmts_opt
                           POP_BLOCK LOAD_CONST
                           COME_FROM_FINALLY suite_stmts_opt END_FINALLY

        tryelsestmt    ::= SETUP_EXCEPT suite_stmts_opt POP_BLOCK
                           except_handler_else else_suite COME_FROM

        tryelsestmtl   ::= SETUP_EXCEPT suite_stmts_opt POP_BLOCK
                           except_handler_else else_suitel JUMP_BACK COME_FROM

        tryelsestmtl   ::= SETUP_EXCEPT suite_stmts_opt POP_BLOCK
                           except_handler_else else_suitel
        tryelsestmtc   ::= SETUP_EXCEPT suite_stmts_opt POP_BLOCK
                           except_handler_else else_suitec COME_FROM

        except_stmt ::= except_cond2 except_suite

        except_cond1 ::= DUP_TOP expr COMPARE_OP
                         jmp_false POP_TOP POP_TOP POP_TOP

        except_cond2 ::= DUP_TOP expr COMPARE_OP
                         jmp_false POP_TOP store POP_TOP

        for_block    ::= l_stmts_opt JUMP_BACK

        # In 2.7 there is occasionally a for_block has an unusual
        # form: there is a JUMP_ABSOLUTE which jumps to the second JUMP_BACK
        # listed below. Both JUMP_BACKS go to the same position so the
        # the JUMP_ABSOLUTE and JUMP_BACK not necessary
        for_block    ::= l_stmts_opt JUMP_ABSOLUTE JUMP_BACK JUMP_BACK
        """

    def p_jump27(self, args):
        """
        iflaststmtl     ::= testexpr c_stmts

        _ifstmts_jump   ::= c_stmts_opt JUMP_FORWARD come_froms
        pb_come_from    ::= POP_BLOCK COME_FROM

        # FIXME: Common with 3.0+
        jmp_false ::= POP_JUMP_IF_FALSE
        jmp_true  ::= POP_JUMP_IF_TRUE

        ret_and    ::= expr JUMP_IF_FALSE_OR_POP return_expr_or_cond COME_FROM
        ret_or     ::= expr JUMP_IF_TRUE_OR_POP return_expr_or_cond COME_FROM
        if_exp_ret ::= expr POP_JUMP_IF_FALSE expr RETURN_END_IF COME_FROM return_expr_or_cond

        # "return a or b if c else d": the or jumps to the final return
        stmt ::= return_if_exp_or
        return_if_exp_or ::= expr POP_JUMP_IF_FALSE expr JUMP_IF_TRUE_OR_POP expr
                             RETURN_END_IF come_froms return_expr RETURN_VALUE
        sstmt ::= return_if_exp_or RETURN_LAST

        # "return a if c else b": the optimizer turned its jump to the
        # return into a return (told from "if c: return a" by its lines)
        stmt ::= return_if_exp
        return_if_exp ::= if_exp_ret RETURN_VALUE
        sstmt ::= return_if_exp RETURN_LAST

        expr_jitop ::= expr JUMP_IF_TRUE_OR_POP
        or         ::= expr_jitop expr COME_FROM
        and        ::= expr JUMP_IF_FALSE_OR_POP expr COME_FROM

        # compare_chained{middle,2} is used exclusively in chained_compare
        compared_chained_middle ::= expr DUP_TOP ROT_THREE COMPARE_OP
                                    JUMP_IF_FALSE_OR_POP compared_chained_middle
                                    COME_FROM
        compared_chained_middle ::= expr DUP_TOP ROT_THREE COMPARE_OP
                                    JUMP_IF_FALSE_OR_POP compare_chained_right COME_FROM

        return_lambda      ::= RETURN_VALUE
        return_lambda      ::= RETURN_VALUE_LAMBDA

        compare_chained_right ::= expr COMPARE_OP return_lambda
        compare_chained_right ::= expr COMPARE_OP return_lambda

        # if_exp_true are for conditions which always evaluate true
        # There is dead or non-optional remnants of the condition code though,
        # and we use that to match on to reconstruct the source more accurately.
        # FIXME: we should do analysis and reduce *only* if there is dead code?
        #        right now we check that expr is "or". Any other nodes types?

        expr             ::= if_exp_true
        if_exp_true      ::= expr JUMP_FORWARD expr COME_FROM

        if_exp           ::= expr jmp_false expr JUMP_FORWARD expr COME_FROM
        if_exp           ::= expr jmp_false expr JUMP_ABSOLUTE expr
        """

    def p_stmt27(self, args):
        """
        stmt ::= ifelsestmtr
        stmt ::= ifelsestmtc

        # assert condition
        assert        ::= assert_expr jmp_true LOAD_ASSERT RAISE_VARARGS_1

        # assert condition, expr
        assert2    ::= assert_expr jmp_true LOAD_ASSERT expr CALL_FUNCTION_1 RAISE_VARARGS_1

        continue   ::= JUMP_BACK JUMP_ABSOLUTE

        for_block  ::= returns _come_froms

        with       ::= expr SETUP_WITH POP_TOP suite_stmts_opt
                       POP_BLOCK LOAD_CONST COME_FROM_WITH
                       WITH_CLEANUP END_FINALLY

        with_as    ::= expr SETUP_WITH store suite_stmts_opt
                       POP_BLOCK LOAD_CONST COME_FROM_WITH
                       WITH_CLEANUP END_FINALLY

        whilestmt         ::= SETUP_LOOP testexpr returns
                              _come_froms POP_BLOCK COME_FROM


        # 2.7.5 (and before to 2.7.0?)
        while1stmt        ::= SETUP_LOOP l_stmts_opt JUMP_BACK COME_FROM
        while1stmt        ::= SETUP_LOOP l_stmts_opt CONTINUE COME_FROM
        while1stmt        ::= SETUP_LOOP returns COME_FROM
        while1elsestmt    ::= SETUP_LOOP l_stmts JUMP_BACK
                              else_suitel COME_FROM

        while1stmt        ::= SETUP_LOOP returns pb_come_from
        while1stmt        ::= SETUP_LOOP l_stmts_opt JUMP_BACK POP_BLOCK COME_FROM

        whilestmt         ::= SETUP_LOOP testexpr l_stmts_opt JUMP_BACK POP_BLOCK
                              _come_froms

        # Should this be JUMP_BACK+ ?
        # JUMP_BACK should all be to the same location
        whilestmt         ::= SETUP_LOOP testexpr l_stmts_opt JUMP_BACK
                              JUMP_BACK POP_BLOCK _come_froms

        while1elsestmt    ::= SETUP_LOOP l_stmts JUMP_BACK POP_BLOCK
                              else_suitel COME_FROM
        whileelsestmt     ::= SETUP_LOOP testexpr l_stmts_opt JUMP_BACK POP_BLOCK
                              else_suitel COME_FROM

        return_stmts      ::= _stmts return_stmt
        return_stmts      ::= return_stmt
        return_stmt       ::= return

        ifstmt            ::= testexpr return_stmts COME_FROM
        ifstmt            ::= testexpr return_if_stmts COME_FROM
        ifelsestmt        ::= testexpr c_stmts_opt JUMP_FORWARD else_suite come_froms
        ifelsestmtc       ::= testexpr c_stmts_opt JUMP_ABSOLUTE else_suitec
        ifelsestmtc       ::= testexpr c_stmts_opt JUMP_FORWARD else_suite come_froms
        ifelsestmtl       ::= testexpr c_stmts_opt JUMP_BACK else_suitel
        ifelsestmtl       ::= testexpr c_stmts_opt CONTINUE else_suitel

        # In the future when we have ifelsestmtl checking we should add something like:
        # ifelsestmtl       ::= testexpr c_stmts_opt JUMP_FORWARD else_suite come_froms
        # c_stmts           ::= ifelsestmtl

        # "if"/"else" statement that ends in a RETURN
        ifelsestmtr       ::= testexpr return_if_stmts COME_FROM returns

        # Common with 2.6
        return_if_lambda   ::= RETURN_END_IF_LAMBDA COME_FROM
        stmt               ::= if_exp_lambda
        stmt               ::= if_exp_not_lambda
        if_exp_lambda      ::= expr jmp_false expr return_if_lambda
                               return_stmt_lambda LAMBDA_MARKER
        if_exp_not_lambda  ::= expr jmp_true expr return_if_lambda
                               return_stmt_lambda LAMBDA_MARKER

        expr               ::= if_exp_not
        if_exp_not         ::= expr jmp_true expr _jump expr COME_FROM

        kv3 ::= expr expr STORE_MAP
        """

    def customize_grammar_rules(self, tokens, customize):
        # 2.7 changes COME_FROM to COME_FROM_FINALLY
        self.remove_rules(
            """
        while1elsestmt ::= SETUP_LOOP l_stmts JUMP_BACK else_suite COME_FROM
        tryfinallystmt ::= SETUP_FINALLY suite_stmts_opt
                           POP_BLOCK LOAD_CONST COME_FROM suite_stmts_opt
                           END_FINALLY
        """
        )
        if "PyPy" in customize:
            # PyPy-specific customizations
            self.addRule(
                """
                        return_if_stmt ::= return_expr RETURN_END_IF come_froms
                        """,
                nop_func,
            )

        super(Python27Parser, self).customize_grammar_rules(tokens, customize)

        # FIXME: Put more in this table
        self.reduce_check_table = {
            "aug_assign1": aug_assign1_check,
            "except_handler": except_handler,
            "for_block": for_block_check.for_block_invalid,
            "ifelsestmt": ifelsestmt,
            "ifelsestmtc": ifelsestmt,
            "or": or_check,
            "tryelsestmt": tryelsestmt,
            "tryelsestmtl": tryelsestmt,
        }

        self.check_reduce["and"] = "AST"
        self.check_reduce["aug_assign1"] = "AST"
        self.check_reduce["if_exp"] = "AST"

        self.check_reduce["except_handler"] = "tokens"
        self.check_reduce["except_handler_else"] = "tokens"

        self.check_reduce["for_block"] = "tokens"

        self.check_reduce["or"] = "AST"
        self.check_reduce["raise_stmt1"] = "AST"
        self.check_reduce["ifelsestmt"] = "AST"
        self.check_reduce["ifelsestmtc"] = "AST"
        self.check_reduce["iflaststmtl"] = "AST"
        self.check_reduce["list_if_not"] = "AST"
        self.check_reduce["list_if"] = "AST"
        self.check_reduce["comp_if"] = "AST"
        self.check_reduce["if_exp_true"] = "tokens"
        self.check_reduce["whilestmt"] = "tokens"
        self.check_reduce["while1elsestmt"] = "AST"
        self.check_reduce["for"] = "tokens"
        self.check_reduce["ifstmt"] = "AST"
        if "testtrue" not in self.check_reduce:
            self.check_reduce["testtrue"] = "tokens"
        if "compare_chained" not in self.check_reduce:
            self.check_reduce["compare_chained"] = "AST"
        # an if whose test is a lone "not x; POP_JUMP_IF_FALSE" (_lone_not_test),
        # a "while 1" whose body's test leaves the loop: for the kinds not
        # checked before, only those checks run (_own_checks_only)
        self._own_checks_only = set()
        for kind in ("while1stmt", "forelsestmt", "forelselaststmt", "forelselaststmtl",
                     "return_if_exp"):
            if kind not in self.check_reduce:
                self.check_reduce[kind] = "tokens"
                self._own_checks_only.add(kind)
        for kind in ("iflaststmt", "ifstmtl", "elifstmt", "ifelsestmtl",
                     "ifelsestmtr", "elifelsestmt", "ifelifstmt", "elifelifstmt",
                     "elifelsestmtr", "iflaststmtl", "ifelsestmt", "ifelsestmtc"):
            if kind not in self.check_reduce:
                self.check_reduce[kind] = "AST"
                self._own_checks_only.add(kind)

        return

    @staticmethod
    def _loop_has_else(tokens, first, last) -> bool:
        """Whether the loop set up at first ends past its POP_BLOCK: a loop
        with no else ends right after it (unless a jump is there, which the
        optimizer threads the SETUP_LOOP through)."""
        k = min(last, len(tokens)) - 1
        while k > first and tokens[k] != "POP_BLOCK":
            k -= 1
        if k <= first or k + 1 >= len(tokens):
            return False
        setup = tokens[first]
        end = setup.off2int() + 3 + setup.attr
        after = tokens[k + 1]
        while after.kind.startswith("COME_FROM") and k + 2 < len(tokens):
            k += 1
            after = tokens[k + 1]
        if after.kind in ("JUMP_FORWARD", "JUMP_ABSOLUTE", "JUMP_BACK", "CONTINUE"):
            return False
        return end > after.off2int()

    @staticmethod
    def _test_leaves_loop(ast, tokens) -> bool:
        """Whether an if's test jumps, when false, to its loop's POP_BLOCK:
        only the loop's own test does (an if in the body jumps back to the
        loop's top, the optimizer threading its jump to the JUMP_BACK)."""
        if ast is None or not len(ast) or ast[0] != "testexpr":
            return False
        test = ast[0][0]
        if test != "testfalse" or len(test) < 2 or not test[1].kind.startswith("jmp_"):
            return False
        jump = test[1][0]
        if jump != "POP_JUMP_IF_FALSE":
            return False
        return any(t == "POP_BLOCK" and t.offset == jump.attr for t in tokens)

    @staticmethod
    def _test_jumps_inside(testexpr, tokens, last) -> bool:
        """Whether an if's test jumps, when false, into the if's own body: the
        statement runs past where its test's jump says it ends ("if a: if
        b: x" followed by more, parsed with the more inside)."""
        best = None
        stack = [testexpr]
        while stack:
            t = stack.pop()
            if isinstance(t, SyntaxTree):
                stack.extend(t)
            elif isinstance(getattr(t, "offset", None), int):
                if best is None or t.offset > best.offset:
                    best = t
        if best is None or best.kind not in ("POP_JUMP_IF_FALSE", "POP_JUMP_IF_TRUE"):
            return False
        target = best.attr
        if last >= len(tokens):
            return False
        end = tokens[last].off2int(prefer_last=False)
        return best.offset < target < end

    @staticmethod
    def _lone_not_test(testexpr) -> bool:
        """Whether an if's whole test is "not x" ending in POP_JUMP_IF_FALSE:
        the peephole optimizer turns that pair into POP_JUMP_IF_TRUE, so it
        only survives as part of an and-chain ("a and (not b and not c)")."""
        if not isinstance(testexpr, SyntaxTree) or testexpr.kind != "testexpr" or not len(testexpr):
            return False
        test = testexpr[0]
        if test.kind != "testfalse" or len(test) < 2:
            return False
        expr, jmp = test[0], test[1]
        while isinstance(expr, SyntaxTree) and expr.kind == "expr" and len(expr) == 1:
            expr = expr[0]
        while isinstance(jmp, SyntaxTree) and len(jmp) == 1:
            jmp = jmp[0]
        return (
            getattr(expr, "kind", "") == "unary_not"
            and getattr(jmp, "kind", "") == "POP_JUMP_IF_FALSE"
        )

    @staticmethod
    def _and_targets_differ(testexpr) -> bool:
        """Whether the and-chain that is an if's whole test has a false jump
        going elsewhere than the test's own: an "and" jumps, when false, where
        the whole test does; the operand belongs to an enclosing if's test."""
        if not isinstance(testexpr, SyntaxTree) or testexpr.kind != "testexpr" or not len(testexpr):
            return False
        test = testexpr[0]
        if test.kind != "testfalse" or len(test) < 2:
            return False

        def jump_of(node):
            while isinstance(node, SyntaxTree) and len(node) == 1:
                node = node[0]
            if getattr(node, "kind", "") == "POP_JUMP_IF_FALSE":
                return node.pattr
            return None

        want = jump_of(test[1])
        if want is None:
            return False
        expr = test[0]
        while True:
            while isinstance(expr, SyntaxTree) and expr.kind == "expr" and len(expr) == 1:
                expr = expr[0]
            if getattr(expr, "kind", "") != "and" or len(expr) < 3:
                return False
            got = jump_of(expr[1])
            if got is not None and got != want:
                return True
            expr = expr[2]

    def reduce_is_invalid(self, rule, ast, tokens, first, last):
        if rule[0] in getattr(self, "_own_checks_only", ()):
            invalid = False
        else:
            invalid = super(Python27Parser, self).reduce_is_invalid(
                rule, ast, tokens, first, last
            )
        if not invalid and rule[0] == "while1stmt" and rule[1] and rule[1][-1] == "pb_come_from":
            # "while 1:" has no test: nothing in its body jumps, when false,
            # to the POP_BLOCK that ends the loop (a "while c:" test does)
            end = last - 1
            while end > first and tokens[end] != "POP_BLOCK":
                end -= 1
            if tokens[end] == "POP_BLOCK":
                pb = tokens[end].off2int()
                for t in tokens[first:end]:
                    if t.kind in ("POP_JUMP_IF_FALSE", "POP_JUMP_IF_TRUE") and t.attr == pb:
                        return True
        if (
            not invalid
            and rule[0].startswith("ifelsestmt")
            and len(rule[1]) > 3
            and rule[1][2] == "JUMP_FORWARD"
            and ast is not None
        ):
            # the then block's jump goes past the else: no more of it there
            try:
                end = int(ast[2].pattr)
            except (TypeError, ValueError):
                end = None
            if end is not None:
                for t in tokens[first:last]:
                    if not t.kind.startswith("COME_FROM") and t.off2int() >= end:
                        return True
        if not invalid and rule == ("testtrue", ("expr", "jmp_true")):
            # A test's POP_JUMP_IF_TRUE the scanner took for an or's (its
            # COME_FROM sits before the target, not on it) ends no if's test
            jmp = tokens[last - 1]
            if jmp.kind == "POP_JUMP_IF_TRUE" and isinstance(jmp.attr, int):
                for k in range(last, len(tokens)):
                    t = tokens[k]
                    if t.kind.startswith("COME_FROM"):
                        if t.attr == jmp.offset and t.off2int() != jmp.attr:
                            # on the conditional jump right before the target
                            at = k + 1
                            while at < len(tokens) and tokens[at].kind.startswith("COME_FROM"):
                                at += 1
                            return at < len(tokens) and tokens[at].kind.startswith(
                                ("POP_JUMP_IF_", "JUMP_IF_")
                            )
                    elif t.off2int() >= jmp.attr:
                        break
        if not invalid and rule[0] == "return_if_exp":
            # the values start no line of their own (one starting a line is
            # an if's return; a lineless last return, the implicit one)
            if any(t.linestart for t in tokens[first + 1:last] if not t.kind.startswith("COME_FROM")):
                return True
            k = first
            while k < last and tokens[k].kind != "RETURN_END_IF":
                k += 1
            k += 1
            while k < last and tokens[k].kind.startswith("COME_FROM"):
                k += 1
            if k >= last or tokens[k].linestart:
                return True
        if not invalid and rule[0].startswith("forelse") and tokens[first] == "SETUP_LOOP":
            # the loop, else included, ends at SETUP_LOOP's target
            try:
                end = int(tokens[first].pattr)
            except (TypeError, ValueError):
                end = None
            if end is not None:
                for t in tokens[first:last]:
                    if not t.kind.startswith("COME_FROM") and t.off2int() >= end:
                        return True
                # ...and no sooner, but for a jump there (the optimizer
                # moved the target past it)
                if (
                    last < len(tokens)
                    and tokens[last].off2int() < end
                    and tokens[last].kind not in ("JUMP_FORWARD", "JUMP_ABSOLUTE", "JUMP_BACK", "CONTINUE")
                    and not tokens[last].kind.startswith("COME_FROM")
                ):
                    return True
        if (
            not invalid
            and ast is not None
            and rule[0].startswith(("if", "elif"))
            and rule[1]
            and rule[1][0] == "testexpr"
            and not getattr(self, "unoptimized", False)
            and (self._lone_not_test(ast[0]) or self._and_targets_differ(ast[0]))
        ):
            return True

        lhs = rule[0]
        n = len(tokens)
        fn = self.reduce_check_table.get(lhs, None)
        if fn:
            invalid = fn(self, lhs, n, rule, ast, tokens, first, last)
        last = min(last, n - 1)
        if invalid:
            return invalid

        if rule == ("ifelsestmtc", ("testexpr", "c_stmts_opt", "JUMP_ABSOLUTE", "else_suitec")):
            # the then part jumps forward past the statement after the else:
            # that statement is the else's own ("else: a; b", not "else: a"
            # and then "b")
            k = last
            while k < n - 1 and tokens[k].kind.startswith("COME_FROM"):
                k += 1
            after = tokens[k]
            if (
                ast[2].attr > after.off2int() > tokens[first].off2int()
                and not after.kind.startswith(("JUMP", "POP_JUMP", "RETURN", "CONTINUE"))
                and after.kind not in ("POP_BLOCK", "END_FINALLY", "BREAK_LOOP", "POP_EXCEPT")
            ):
                return True

        if lhs == "for" and tokens[first] == "SETUP_LOOP":
            # a loop whose block reaches past its POP_BLOCK has an else
            for k in range(last - 1, first, -1):
                if tokens[k] == "POP_BLOCK":
                    break
            else:
                return False
            def target(t):
                if t.kind in ("SETUP_LOOP", "JUMP_FORWARD"):
                    return t.offset + 3 + t.attr
                return t.attr

            loop_end = target(tokens[first])
            j = k + 1
            while j < len(tokens) and tokens[j].kind.startswith("COME_FROM"):
                j += 1
            if j >= len(tokens):
                return False
            if not isinstance(tokens[j].offset, int):
                return False
            if loop_end <= tokens[k].offset + 1:
                return False
            # The optimizer threads the loop's end through jumps: where the
            # loop's end and what follows its POP_BLOCK lead alike, no else.
            by_offset = {t.offset: t for t in tokens if isinstance(t.offset, int)}

            def final(off):
                seen = set()
                while off in by_offset and off not in seen:
                    seen.add(off)
                    t = by_offset[off]
                    if t.kind not in ("JUMP_FORWARD", "JUMP_ABSOLUTE", "JUMP_BACK", "CONTINUE"):
                        break
                    off = target(t)
                return off

            return final(loop_end) != final(tokens[j].offset)

        if lhs == "while1elsestmt" and "POP_BLOCK" in rule[1]:
            # "while 1:" ends only by break: nothing jumps to its POP_BLOCK.
            # A test that does was the loop's own ("while c: ... else:").
            pop_block = ast[rule[1].index("POP_BLOCK")]
            for t in tokens[first:last]:
                if t.kind.startswith(("POP_JUMP_IF", "JUMP_IF_")) and t.attr == pop_block.offset:
                    return True
            return False

        if rule == ("comp_if", ("expr", "jmp_false", "comp_iter")):
            jmp_false = ast[1]
            if jmp_false[0] == "POP_JUMP_IF_FALSE":
                return tokens[first].offset < jmp_false[0].attr < tokens[last].offset
            pass
        elif (rule[0], rule[1][0:5]) == (
            "if_exp",
            ("expr", "jmp_false", "expr", "JUMP_ABSOLUTE", "expr"),
        ):
            jmp_false = ast[1]
            if jmp_false[0] == "POP_JUMP_IF_FALSE":
                else_instr = ast[4].first_child()
                if jmp_false[0].attr != else_instr.offset:
                    return True
                end_offset = ast[3].attr
                return end_offset < tokens[last].offset
            pass
        elif rule[0] == "raise_stmt1":
            return ast[0] == "expr" and ast[0][0] == "or"
        elif rule[0] in ("assert", "assert2"):
            jump_inst = ast[1][0]
            jump_target = jump_inst.attr
            return not (
                last >= len(tokens)
                or jump_target == tokens[last].offset
                or jump_target == next_offset(ast[-1].op, ast[-1].opc, ast[-1].offset)
            )
        elif rule == ("ifstmt", ("testexpr", "_ifstmts_jump")):
            if ast is not None and self._test_jumps_inside(ast[0], tokens, last):
                return True
            for i in range(last - 1, last - 4, -1):
                t = tokens[i]
                if t == "JUMP_FORWARD":
                    return t.attr > tokens[min(last, len(tokens) - 1)].off2int()
                elif t not in ("POP_TOP", "COME_FROM"):
                    break
                pass
            pass
        elif lhs == "iflaststmtl" and self._test_leaves_loop(ast, tokens):
            return True
        elif lhs == "compare_chained" and ast is not None and ast[-1] == "_come_froms":
            # its come-froms are its own jumps': one from a jump before it
            # ends an "and"/"or" the chain is the last operand of
            start = tokens[first].off2int()

            def come_froms(node):
                for n in node:
                    if hasattr(n, "kind") and n.kind.startswith("COME_FROM"):
                        yield n
                    elif not hasattr(n, "pattr") and len(n):
                        yield from come_froms(n)

            if any(
                isinstance(c.attr, int) and c.attr < start for c in come_froms(ast[-1])
            ):
                return True
        elif rule == ("iflaststmtl", ("testexpr", "c_stmts")):
            testexpr = ast[0]
            if testexpr[0] in ("testfalse", "testtrue"):
                test = testexpr[0]
                if len(test) > 1 and test[1].kind.startswith("jmp_"):
                    jmp_target = test[1][0].attr
                    if last == len(tokens):
                        last -= 1
                    while isinstance(tokens[first].offset, str) and first < last:
                        first += 1
                    if first == last:
                        return True
                    while first < last and isinstance(tokens[last].offset, str):
                        last -= 1
                    return tokens[first].off2int() < jmp_target < tokens[last].off2int()
                    pass
                pass
            pass
        elif rule == ("and", ("expr", "JUMP_IF_FALSE_OR_POP", "expr", "COME_FROM")):
            # The optimizer threads a false jump only through jumps that keep
            # it false: one past the "and" means the "and" goes on ("b and
            # (c or d)", not "(b and c) or d"), unless what follows it jumps
            # on false there too ("a and b and c").
            jump = ast[1]
            if jump.attr > ast[3].off2int():
                i = last
                while i < len(tokens) and tokens[i] == "COME_FROM":
                    i += 1
                if i >= len(tokens):
                    return True
                after = tokens[i]
                return not (
                    after in ("JUMP_IF_FALSE_OR_POP", "POP_JUMP_IF_FALSE")
                    and after.attr == jump.attr
                )
        elif rule == ("list_if_not", ("expr", "jmp_true", "list_iter")):
            jump_inst = ast[1][0]
            jump_offset = jump_inst.attr
            return jump_inst.offset < jump_offset < tokens[last].offset
        elif rule == ("list_if", ("expr", "jmp_false", "list_iter")):
            jump_inst = ast[1][0]
            jump_offset = jump_inst.attr
            return jump_inst.offset < jump_offset < tokens[last].offset
        elif rule == ("or", ("expr", "jmp_true", "expr", "\\e_come_from_opt")):
            # Test that jmp_true doesn't jump inside the middle the "or"
            # or that it jumps to the same place as the end of "and"
            jmp_true = ast[1][0]
            jmp_target = jmp_true.offset + jmp_true.attr + 3
            return not (
                jmp_target == tokens[last].offset
                or tokens[last].pattr == jmp_true.pattr
            )

        elif (
            rule[0] == "whilestmt"
            and rule[1][0] == "SETUP_LOOP"
            and rule[1][-2:] in (("POP_BLOCK", "_come_froms"), ("POP_BLOCK", "\\e__come_froms"))
            and self._loop_has_else(tokens, first, last)
        ):
            return True
        elif rule[0] == "whilestmt" and rule[1][0:-2] == (
            "SETUP_LOOP",
            "testexpr",
            "l_stmts_opt",
            "JUMP_BACK",
            "JUMP_BACK",
        ):
            # Make sure that the jump backs all go to the same place
            i = last - 1
            while tokens[i] != "JUMP_BACK":
                i -= 1
            return tokens[i].attr != tokens[i - 1].attr
        elif rule[0] == "if_exp_true":
            # right after a test's jump: the branches of "a if (not) c else b"
            return (first) > 0 and tokens[first - 1] in ("POP_JUMP_IF_FALSE", "POP_JUMP_IF_TRUE")

        return False


class Python27ParserSingle(Python27Parser, PythonParserSingle):
    pass


if __name__ == "__main__":
    # Check grammar
    p = Python27Parser()
    p.check_grammar()
    from xdis.version_info import IS_PYPY, PYTHON_VERSION_TRIPLE

    if PYTHON_VERSION_TRIPLE[:2] == (2, 7):
        lhs, rhs, tokens, right_recursive, dup_rhs = p.check_sets()
        from uncompyle6.scanner import get_scanner

        s = get_scanner(PYTHON_VERSION_TRIPLE, IS_PYPY)
        opcode_set = set(s.opc.opname).union(
            set(
                """JUMP_BACK CONTINUE RETURN_END_IF COME_FROM
               LOAD_GENEXPR LOAD_ASSERT LOAD_SETCOMP LOAD_DICTCOMP
               LAMBDA_MARKER RETURN_LAST
            """.split()
            )
        )
        remain_tokens = set(tokens) - opcode_set
        import re

        remain_tokens = set([re.sub(r"_\d+$", "", t) for t in remain_tokens])
        remain_tokens = set([re.sub("_CONT$", "", t) for t in remain_tokens])
        remain_tokens = set(remain_tokens) - opcode_set
        print(remain_tokens)
        # p.dump_grammar()
