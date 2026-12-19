#  Copyright (c) 2020 Rocky Bernstein

from uncompyle6.parsers.treenode import SyntaxTree

def tryelsestmt(self, lhs, n, rule, ast, tokens, first, last):
    # Check the end of the except handler that there isn't a jump from
    # inside the except handler to the end. If that happens
    # then this is a "try" with no "else".

    # for t in range(first, last):
    #     print(tokens[t])
    # print("=" * 30)

    except_handler = ast[3]

    if self.version[:2] == (2, 7) and len(ast) > 4:
        # the except clauses jump past the else block: one that lands inside
        # it ends the else there, so this else runs too far
        from uncompyle6.semantics.final_else import _clause_exits, _first_offset

        else_start = _first_offset(ast[4])
        offsets = []
        stack = [ast[4]]
        while stack:
            t = stack.pop()
            if isinstance(t, SyntaxTree):
                stack.extend(t)
            elif isinstance(getattr(t, "offset", None), int):
                offsets.append(t.offset)
        end = max(offsets) if offsets else None
        if else_start is not None and end is not None:
            exits = _clause_exits(except_handler)
            for t in exits:
                if else_start < t < end:
                    return True
            # ...and one past the else's end: the else runs on to there (but
            # for jumps, which the optimizer threads the exits through)
            forward = [t for t in exits if t > end]
            if forward and last < len(tokens):
                nxt = tokens[last]
                if (
                    nxt.off2int() < min(forward)
                    and not nxt.kind.startswith(("COME_FROM", "JUMP", "CONTINUE", "RETURN"))
                ):
                    return True

    if except_handler == "except_handler_else":
        except_handler = except_handler[0]
    if except_handler == "except_handler":

        come_from = except_handler[-1]
        # We only care about the *first* come_from because that is the
        # the innermost one. So if the "tryelse" is invalid (should be a "try")
        # it will be invalid here.
        if come_from == "COME_FROM":
            first_come_from = except_handler[-1]
        elif come_from == "END_FINALLY":
            return False
        else:
            assert come_from == "come_froms"
            first_come_from = come_from[0]

        leading_jump = except_handler[0]

        # We really don't care that this is a jump per-se. But
        # we could also check that this jumps to the end of the except if
        # desired.
        if isinstance(leading_jump, SyntaxTree):
            except_handler_first_offset = leading_jump.first_child().off2int()
        else:
            except_handler_first_offset = leading_jump.off2int()

        if first_come_from.attr < tokens[first].offset:
            return True
        return first_come_from.attr > except_handler_first_offset
    return False
