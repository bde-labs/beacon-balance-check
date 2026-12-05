from typing import Any, Dict

from .model import at_least


def max_effective_balance(cons: Dict[str, int], fork: str, prefix: str) -> int:
    if prefix == "0x02" and at_least(fork, "electra"):
        return cons["MAX_EFFECTIVE_BALANCE_ELECTRA"]
    return cons["MAX_EFFECTIVE_BALANCE"]


def updated_effective_balance(cons: Dict[str, int], fork: str, v: Dict[str, Any]) -> int:
    inc = cons["EFFECTIVE_BALANCE_INCREMENT"]
    step = inc // cons["HYSTERESIS_QUOTIENT"]
    down = step * cons["HYSTERESIS_DOWNWARD_MULTIPLIER"]
    up = step * cons["HYSTERESIS_UPWARD_MULTIPLIER"]
    bal, eff = v["balance"], v["effective_balance"]
    if bal + down < eff or eff + up < bal:
        return min(bal - bal % inc, max_effective_balance(cons, fork, v["credential_prefix"]))
    return eff


def floor_increment(cons: Dict[str, int], value: int) -> int:
    return value - value % cons["EFFECTIVE_BALANCE_INCREMENT"]


def churn_limits(cons: Dict[str, int], fork: str, total: int) -> Dict[str, int]:
    """Electra and Fulu: balance, activation_exit, consolidation. Gloas: activation, exit, consolidation (provisional)."""
    if fork == "gloas":
        exit_limit = floor_increment(cons, max(cons["MIN_PER_EPOCH_CHURN_LIMIT_ELECTRA"], total // cons["CHURN_LIMIT_QUOTIENT_GLOAS"]))
        return {
            "activation": min(cons["MAX_PER_EPOCH_ACTIVATION_EXIT_CHURN_LIMIT"], exit_limit),
            "exit": exit_limit,
            "consolidation": floor_increment(cons, total // cons["CONSOLIDATION_CHURN_LIMIT_QUOTIENT"]),
        }
    balance = floor_increment(cons, max(cons["MIN_PER_EPOCH_CHURN_LIMIT_ELECTRA"], total // cons["CHURN_LIMIT_QUOTIENT"]))
    activation_exit = min(cons["MAX_PER_EPOCH_ACTIVATION_EXIT_CHURN_LIMIT"], balance)
    return {"balance": balance, "activation_exit": activation_exit, "consolidation": balance - activation_exit}


def exit_epochs(data: Dict[str, Any]) -> Dict[str, int]:
    cons, fork, state = data["cons"], data["fork"], data["state"]
    limits = churn_limits(cons, fork, data["total"])
    per_epoch = limits["exit"] if fork == "gloas" else limits["activation_exit"]
    earliest = state["earliest_exit_epoch"]
    to_consume = state["exit_balance_to_consume"]
    out: Dict[str, int] = {}
    for vid in data["exits"]:
        amount = data["vmap"][vid]["effective_balance"]
        floor_epoch = state["current_epoch"] + 1 + cons["MAX_SEED_LOOKAHEAD"]
        new_earliest = max(earliest, floor_epoch)
        available = per_epoch if earliest < new_earliest else to_consume
        if per_epoch > 0 and amount > available:
            extra = (amount - available - 1) // per_epoch + 1
            new_earliest += extra
            available += extra * per_epoch
        elif amount > available:
            raise ValueError("zero churn")
        earliest, to_consume = new_earliest, available - amount
        out[vid] = earliest
    return out


def slashing_amounts(data: Dict[str, Any], vid: str) -> Dict[str, int]:
    cons, fork = data["cons"], data["fork"]
    eff = data["vmap"][vid]["effective_balance"]
    electra = at_least(fork, "electra")
    initial = eff // cons["MIN_SLASHING_PENALTY_QUOTIENT_ELECTRA" if electra else "MIN_SLASHING_PENALTY_QUOTIENT_BELLATRIX"]
    whistle = eff // cons["WHISTLEBLOWER_REWARD_QUOTIENT_ELECTRA" if electra else "WHISTLEBLOWER_REWARD_QUOTIENT"]
    proposer = whistle * cons["PROPOSER_WEIGHT"] // cons["WEIGHT_DENOMINATOR"]
    sl = data["slashing"]
    inc, total = cons["EFFECTIVE_BALANCE_INCREMENT"], data["total"]
    adjusted = min(sl["sum"] * cons["PROPORTIONAL_SLASHING_MULTIPLIER_BELLATRIX"], total)
    if at_least(sl["pfork"], "electra"):
        correlation = adjusted // (total // inc) * (eff // inc)
    else:
        correlation = eff // inc * adjusted // total * inc
    return {"initial": initial, "correlation": correlation, "whistleblower": whistle, "proposer": proposer}
