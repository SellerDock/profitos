"""Validation and cached compilation of user-supplied SKU patterns."""
import logging
import re
import re._parser as sre_parse
from functools import lru_cache

logger = logging.getLogger(__name__)
MAX_PATTERN_LENGTH = 200
MAX_INPUT_LENGTH = 300
_REPEATS = {sre_parse.MAX_REPEAT, sre_parse.MIN_REPEAT, sre_parse.POSSESSIVE_REPEAT}


def _check_tree(tree, inside_repeat=False, unbounded_repeat=False):
    for op, arg in tree:
        if op in (sre_parse.ASSERT, sre_parse.ASSERT_NOT, sre_parse.GROUPREF, sre_parse.GROUPREF_EXISTS):
            raise ValueError("Wzorzec nie może zawierać odwołań wstecznych ani asercji lookaround")
        if op in _REPEATS:
            _, maximum, child = arg
            if inside_repeat and maximum > 1:
                raise ValueError("Wzorzec zawiera niebezpieczne zagnieżdżone kwantyfikatory")
            _check_tree(child, inside_repeat or maximum > 1, unbounded_repeat or maximum == sre_parse.MAXREPEAT)
        elif op == sre_parse.SUBPATTERN:
            _check_tree(arg[-1], inside_repeat, unbounded_repeat)
        elif op == sre_parse.BRANCH:
            if unbounded_repeat:
                raise ValueError("Wzorzec zawiera alternatywę w nieograniczonym powtórzeniu")
            for branch in arg[1]:
                _check_tree(branch, inside_repeat, unbounded_repeat)
        elif op == sre_parse.ATOMIC_GROUP:
            _check_tree(arg, inside_repeat, unbounded_repeat)


def compile_safe_regex(pattern: str) -> re.Pattern:
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise ValueError("Wzorzec może mieć najwyżej 200 znaków")
    try:
        tree = sre_parse.parse(pattern)
        _check_tree(tree)
        return re.compile(pattern)
    except (re.error, OverflowError, RecursionError) as exc:
        raise ValueError(f"Nieprawidłowy wzorzec wyrażenia regularnego: {exc}") from exc


@lru_cache(maxsize=1024)
def cached_safe_regex(pattern: str) -> re.Pattern | None:
    try:
        return compile_safe_regex(pattern)
    except ValueError as exc:
        logger.warning("Pominięto niebezpieczny lub nieprawidłowy wzorzec SKU: %s", exc)
        return None
