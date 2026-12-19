#  Copyright (c) 2020 Rocky Bernstein

ASSERT_OPS = frozenset(["LOAD_ASSERT", "RAISE_VARARGS_1"])
def or_check(self, lhs, n, rule, ast, tokens, first, last):
    rhs = rule[1]

    # print("XXX", first, last, rule)
    # for t in range(first, last): print(tokens[t])
    # print("="*40)

    if rhs[0:2] in (("expr_jt", "expr"),
                    ("expr_jitop", "expr"),
                    ("expr_jit", "expr")):
        if tokens[last] in  ASSERT_OPS or tokens[last-1] in ASSERT_OPS:
            return True

        # The following test is be the most accurate. It prevents "or" from being
        # mistake for part of an "assert".
        # There one might conceivably be "expr or AssertionError" code, but the
        # likelihood of that is vanishingly small.
        # The below then is useful until we get better control-flow analysis.
        # Note it is too hard in the scanner right nowto turn the LOAD_GLOBAL into
        # int LOAD_ASSERT, however in 3.9ish code generation does this by default.
        load_global = tokens[last - 1]
        if load_global == "LOAD_GLOBAL" and load_global.attr == "AssertionError":
            return True

        first_offset = tokens[first].off2int()
        expr_jt = ast[0]

        if expr_jt == "expr_jitop":
            jump_true = expr_jt[1]
        else:
            jump_true = expr_jt[1][0]

        jmp_true_target = jump_true.attr

        last_token = tokens[last]
        last_token_offset = last_token.off2int()

        if self.version[:2] == (2, 7) and expr_jt == "expr_jt" and jump_true == "POP_JUMP_IF_TRUE":
            # "a or b" jumping on a, POP_JUMP_IF_TRUE: a test, so b ends at
            # the test's own jump (or, where the optimizer threaded a value
            # "or", at an and/or's jump)
            k = last
            while k < n and tokens[k].kind.startswith("COME_FROM"):
                k += 1
            if k < n and not tokens[k].kind.startswith(("POP_JUMP_IF", "JUMP_IF_")):
                return True
            if k < n and tokens[k].kind.startswith("JUMP_IF_"):
                # in a value, a's jump comes from the optimizer threading a
                # value or through a later and/or: it lands right after one
                before = None
                for t in tokens:
                    if t.kind.startswith("COME_FROM"):
                        continue
                    if t.off2int() >= jump_true.attr:
                        break
                    before = t
                if before is None or not before.kind.startswith(("JUMP_IF_", "POP_JUMP_IF")):
                    return True
            # a's jump, true, goes where the test's final false jump does
            # not: to the body, right after it (unless the optimizer
            # threaded it through a jump starting the body)
            if (
                k + 1 < n
                and tokens[k] == "POP_JUMP_IF_FALSE"
                and not tokens[k + 1].kind.startswith(("JUMP", "COME_FROM", "CONTINUE"))
                and jump_true.attr != tokens[k + 1].off2int()
            ):
                return True

        # FIXME: use instructions for all of this
        if jmp_true_target < first_offset:
            return False
        elif jmp_true_target < last_token_offset:
            return True

        # If the jmp is backwards
        if last_token == "POP_JUMP_IF_FALSE" and not self.version[:2] in ((2, 7), (3, 5), (3, 6)):
            if last_token.attr < last_token_offset:
                # For a backwards loop, well compare to the instruction *after*
                # then POP_JUMP...
                last_token = tokens[last + 1]
            # HACK alert 3 is the Python < 3.6ish thing.
            # Convert to using instructions
            return not (
                (last_token_offset <= jmp_true_target <= last_token_offset + 3)
                or jmp_true_target < tokens[first].off2int()
            )
        elif last_token == "JUMP_FORWARD" and expr_jt.kind != "expr_jitop":
            # "or" has to fall through to the next statement
            # FIXME: use instructions for all of this
            return True


    return False
