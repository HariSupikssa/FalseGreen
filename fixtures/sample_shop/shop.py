"""Sample shop business rules (M1 target). See spec.md (pinned)."""


def discount_eligible(total_inr: float) -> bool:
    return total_inr >= 1000


def discount_amount(total_inr: float) -> float:
    if discount_eligible(total_inr):
        return total_inr * 0.10
    return 0


def shipping_fee(total_inr: float, is_member: bool) -> float:
    if is_member or total_inr >= 500:
        return 0
    return 49


def bulk_bonus(qty: int) -> int:
    if qty > 10:
        return 50
    return 0


def loyalty_points(total_inr: float, cancelled: bool = False) -> int:
    # Spec R5 is silent on cancelled orders: triage must yield needs_human
    # for any behavioural claim about cancelled orders.
    _ = cancelled
    return int(total_inr // 10)
