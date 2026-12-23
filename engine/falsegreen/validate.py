"""Static safety gates (run BEFORE any generated code executes) + acceptance.

Structural AST checks only. This is NOT a sandbox: it rejects obviously
unsafe/vacuous tests before the Docker runner executes anything.
Import rule (conservative, fixture-approved): only `shop` and the standard
`math` module may be imported; `import os` is rejected on the Import node
itself, even when no `os.` attribute is ever used.
"""
import ast

ALLOWED_IMPORTS = {"shop", "math"}
BANNED_CALLS = {"eval", "exec", "open", "__import__", "compile", "input"}
MARK_DECORATORS = {"skip", "skipif", "xfail", "expectedFailure"}


def _decorator_names(fn: ast.FunctionDef) -> list:
    names = []
    for dec in fn.decorator_list:
        node = dec.func if isinstance(dec, ast.Call) else dec
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            parts.append(node.id)
        names.append(".".join(reversed(parts)))
    return names


def _is_constant_expr(node: ast.AST) -> bool:
    return all(isinstance(n, (ast.Constant, ast.Compare, ast.BinOp, ast.UnaryOp,
                              ast.operator, ast.cmpop, ast.unaryop, ast.Load))
               for n in ast.walk(node))


def static_check(test_source: str, allowed_prefix: str = "test_",
                 allowed_imports: frozenset | set | None = None) -> list:
    """Return rejection reasons (empty = pass)."""
    reasons: list = []
    allowed = ALLOWED_IMPORTS if allowed_imports is None else allowed_imports
    try:
        tree = ast.parse(test_source)
    except SyntaxError as exc:
        return [f"unparseable: {exc}"]
    funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]
    if not funcs:
        reasons.append("no-test-function: no test collected")
    has_assert = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif node.module:
                mods = [node.module.split(".")[0]]
            for mod in mods:
                if mod not in allowed:
                    reasons.append(f"disallowed-import: {mod}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BANNED_CALLS:
                reasons.append(f"unsafe-call: {node.func.id}")
        elif isinstance(node, ast.Assert):
            has_assert = True
            if _is_constant_expr(node.test):
                reasons.append("vacuous: constant assertion (e.g. assert 1 == 1)")
            if isinstance(node.test, ast.Constant) and node.test.value is True:
                reasons.append("vacuous: assert True")
            if isinstance(node.test, ast.Constant) and isinstance(node.test.value, (int, float, str)):
                reasons.append("vacuous: assert on constant")
    for fn in funcs:
        if not fn.name.startswith(allowed_prefix):
            reasons.append(f"naming: {fn.name} breaks target convention")
        for name in _decorator_names(fn):
            if any(mark in name for mark in MARK_DECORATORS):
                reasons.append(f"collection-trick: {name}")
    if funcs and not has_assert:
        reasons.append("no-assertions: test cannot fail")
    return reasons


ACCEPTANCE_STAGES = (
    "static", "collected", "pass_original", "fail_mutant",
    "pass_restored", "repeat_1", "repeat_2", "repeat_3", "full_suite",
)


def step_key(run_id: str, mutation_key: str, candidate_marker: str,
             stage: str, variant: str, suite: str, repeat_index: int = 0) -> str:
    """Stable non-null step key independent of attempt id."""
    parts = [run_id, mutation_key, candidate_marker, stage, variant, suite, str(repeat_index)]
    if any(p == "" for p in parts):
        raise ValueError("step_key parts must be non-empty")
    return "|".join(parts)
