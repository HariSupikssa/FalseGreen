"""Deterministic OFFLINE author double. NOT a model, never counted as one.

Derives a boundary test from verified evidence (function name + threshold
parsed from the mutation context), so the offline M1 path can be exercised
end-to-end before any authorized live Tirion probe. Output is labelled
`author: offline-double` in every artifact it touches.
"""


def boundary_test(function_name: str, threshold: int) -> str:
    return (
        "from shop import " + function_name + "\n\n\n"
        "def test_" + function_name + "_at_exact_threshold():\n"
        f"    assert {function_name}({threshold}) is True  # author: offline-double\n"
    )
