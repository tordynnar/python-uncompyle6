# Python repr() for complex numbers, and a little broken for floats.
# Until such time it is fixed, we'll do a better.
# More could be done here though.

from math import copysign

from xdis.cross_types import UnicodeForPython3


def get_code_name(code) -> str:
    code_name = code.co_name
    if isinstance(code_name, UnicodeForPython3):
        return code_name.value.decode("utf-8")
    return code_name


def py2_str_repr(v, unicode_literals: bool = False) -> str:
    """Source text for a Python 2 string constant, read by a Python 3 decompiler.

    Python 2 ``str`` constants arrive as ``bytes`` (or as ``str`` when they were
    valid UTF-8: xdis decodes those), ``unicode`` constants as xdis's
    ``UnicodeForPython3`` holding the UTF-8 bytes. The literal is built from those
    bytes and escapes everything non-ASCII, so it compiles to the same constant on
    Python 2 whatever the source file's encoding. Under ``from __future__ import
    unicode_literals`` an unprefixed literal is unicode, so ``str`` takes a ``b``
    prefix and ``unicode`` none.
    """
    if isinstance(v, UnicodeForPython3):
        text = v.value.decode("utf-8", "surrogatepass")
        literal = ascii(text)
        return literal if unicode_literals else "u" + literal
    if isinstance(v, str):
        v = v.encode("utf-8", "surrogatepass")
    literal = repr(v)  # b'...', escaped as a Python 2 str literal would be
    return literal if unicode_literals else literal[1:]


def is_negative_zero(n):
    """Returns true if n is -0.0"""
    return n == 0.0 and copysign(1, n) == -1


def better_repr(v, version, unicode_literals: bool = False):
    """Work around Python's unorthogonal and unhelpful repr() for primitive float
    and complex, and give Python 2 strings their Python 2 literal."""
    if version < (3, 0) and isinstance(v, (str, bytes)):
        return py2_str_repr(v, unicode_literals)
    if isinstance(v, float):
        # float values 'nan' and 'inf' are not directly
        # representable in Python before Python 3.5. In Python 3.5
        # it is accessible via a library constant math.inf.  We
        # will canonicalize representation of these value as
        # float('nan') and float('inf')
        if version < (3, 0) and str(v) in ("inf", "-inf"):
            # Python 2 parses an overflowing literal to a float constant;
            # float('inf') would be a call, not a constant.
            return "1e10000" if v > 0 else "-1e10000"
        if str(v) in frozenset(["nan", "-nan", "inf", "-inf"]):
            return "float('%s')" % v
        elif is_negative_zero(v):
            return "-0.0"
        return repr(v)
    elif isinstance(v, complex):
        if version < (3, 0) and v.real == 0.0 and not is_negative_zero(v.real):
            # an imaginary literal; any other complex is a fold (unfold)
            if str(v.imag) in ("inf", "-inf", "nan"):
                return "%sj" % better_repr(v.imag, version)
            return repr(v)
        real = better_repr(v.real, version)
        imag = better_repr(v.imag, version)
        # FIXME: we could probably use repr() in most cases
        # sort out when that's possible.
        # The below is however round-tripable, and Python's repr() isn't.
        return "complex(%s, %s)" % (real, imag)
    elif isinstance(v, tuple):
        if len(v) == 1:
            return "(%s,)" % better_repr(v[0], version, unicode_literals)
        return "(%s)" % ", ".join(better_repr(i, version, unicode_literals) for i in v)
    elif isinstance(v, list):
        if len(v) == 1:
            return "[%s,]" % better_repr(v[0], version, unicode_literals)
        return "[%s]" % ", ".join(better_repr(i, version, unicode_literals) for i in v)
    # TODO: elif deal with sets and dicts
    else:
        return repr(v)
