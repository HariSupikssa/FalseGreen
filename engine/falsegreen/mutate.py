"""AST mutation operators (CMP, ARITH, CONST, BOOL) with stable unique keys.

mutation_key = sha256(pinned_sha | path | operator | full-span | op-index | replacement)[:16]
Full span = lineno:col-end_lineno:end_col. Operator index disambiguates
nodes sharing a start position (e.g. the two Add nodes in `a+b+c`).
Booleans are excluded from numeric edits (bool subclasses int in Python).
apply_one() makes exactly one edit in memory, compile-checks the result,
and proves the AST differs at exactly one site. It never writes to disk.
"""
import ast
import copy
import hashlib

OPERATORS = ("CMP", "ARITH", "CONST", "BOOL")
CMP_SWAPS = {"Lt": "LtE", "LtE": "Lt", "Gt": "GtE", "GtE": "Gt", "Eq": "NotEq", "NotEq": "Eq"}
ARITH_SWAPS = {"Add": "Sub", "Sub": "Add", "Mult": "Div", "Div": "Mult"}
BOOL_SWAPS = {"And": "Or", "Or": "And"}


def stable_key(pinned_sha: str, path: str, operator: str, span: str,
               op_index: int, replacement: str) -> str:
    raw = "|".join([pinned_sha, path, operator, span, str(op_index), replacement])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def source_digest(source: str) -> str:
    framed = f"{len(source)}:".encode() + source.encode()
    return hashlib.sha256(framed).hexdigest()


def _span(node) -> str:
    return f"{node.lineno}:{node.col_offset}-{node.end_lineno}:{node.end_col_offset}"


def _candidates(tree) -> list:
    """Yield (kind, node, op_name) for every mutable site, in walk order."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            name = type(node.ops[0]).__name__
            if name in CMP_SWAPS:
                out.append(("CMP", node, name))
        elif isinstance(node, ast.BinOp) and type(node.op).__name__ in ARITH_SWAPS:
            out.append(("ARITH", node, type(node.op).__name__))
        elif isinstance(node, ast.BoolOp) and type(node.op).__name__ in BOOL_SWAPS:
            out.append(("BOOL", node, type(node.op).__name__))
        elif isinstance(node, ast.Constant) and not isinstance(node.value, bool) \
                and isinstance(node.value, (int, float)):
            out.append(("CONST", node, repr(node.value)))
    return out


def generate(source: str, path: str, pinned_sha: str) -> list:
    tree = ast.parse(source)
    out = []
    counters: dict = {}
    for kind, node, op_name in _candidates(tree):
        span = _span(node)
        occ_key = (kind, span)
        op_index = counters.get(occ_key, 0)
        counters[occ_key] = op_index + 1
        replacement = _replacement(kind, op_name, node)
        out.append({
            "operator": kind, "span": span, "op_index": op_index,
            "replacement": replacement, "source_digest": source_digest(source),
            "key": stable_key(pinned_sha + source_digest(source), path, kind, span, op_index, replacement),
        })
    return out


def _replacement(kind: str, op_name: str, node) -> str:
    if kind == "CMP":
        return f"{op_name}->{CMP_SWAPS[op_name]}"
    if kind == "ARITH":
        return f"{op_name}->{ARITH_SWAPS[op_name]}"
    if kind == "BOOL":
        return f"{op_name}->{BOOL_SWAPS[op_name]}"
    return f"{node.value!r}->{node.value + 1!r}"


def _apply_to_node(kind: str, node, op_name: str):
    if kind == "CMP":
        node.ops[0] = getattr(ast, CMP_SWAPS[op_name])()
    elif kind == "ARITH":
        node.op = getattr(ast, ARITH_SWAPS[op_name])()
    elif kind == "BOOL":
        node.op = getattr(ast, BOOL_SWAPS[op_name])()
    elif kind == "CONST":
        node.value = node.value + 1  # type: ignore[operator]


def apply_one(source: str, mutation: dict) -> str:
    """Return mutated source with exactly one genuine edit. In-memory only."""
    tree = ast.parse(source)
    sites = _candidates(tree)
    counters: dict = {}
    target = None
    for kind, node, op_name in sites:
        span = _span(node)
        occ_key = (kind, span)
        op_index = counters.get(occ_key, 0)
        counters[occ_key] = op_index + 1
        if (kind == mutation["operator"] and span == mutation["span"]
                and op_index == mutation["op_index"]):
            target = (kind, node, op_name)
            break
    if mutation.get("source_digest") != source_digest(source):
        raise ValueError("stale mutation record: source digest mismatch")
    if target is None:
        raise ValueError(f"mutation site not found: {mutation}")
    before = ast.dump(ast.parse(source))
    kind, node, op_name = target
    _apply_to_node(kind, node, op_name)
    mutated = ast.unparse(tree)
    compile(mutated, "<mutant>", "exec")  # INVALID if this raises
    if _changed_sites(ast.parse(source), ast.parse(mutated)) != 1:
        raise ValueError("mutation did not produce exactly one changed site")
    _ = before
    return mutated


def _shallow(node: ast.AST) -> str:
    parts = [type(node).__name__]
    for field, value in ast.iter_fields(node):
        if not isinstance(value, (ast.AST, list)):
            parts.append(f"{field}={value!r}")
    return "|".join(parts)


def _changed_sites(a: ast.AST, b: ast.AST) -> int:
    # Exactly one intended change = exactly one node whose own (shallow)
    # operator/value changed; ancestors keep identical shallow forms.
    na = [_shallow(n) for n in ast.walk(a)]
    nb = [_shallow(n) for n in ast.walk(b)]
    if len(na) != len(nb):
        return abs(len(na) - len(nb)) + 1
    return sum(1 for x, y in zip(na, nb) if x != y)
