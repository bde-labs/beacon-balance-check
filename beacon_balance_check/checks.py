from typing import Any, Dict, List

from .calc import churn_limits, exit_epochs, slashing_amounts, updated_effective_balance
from .model import Finding, at_least


def add(out: List[Finding], where: str, check: str, severity: str, message: str) -> None:
    out.append(Finding(where, check, severity, message))


def compare(out: List[Finding], where: str, check: str, label: str, stated: int, expected: int) -> None:
    if stated != expected:
        add(out, where, check, "error", label + " stated " + str(stated) + ", expected " + str(expected))


def audit(data: Dict[str, Any]) -> List[Finding]:
    out: List[Finding] = []
    stated, fork, cons = data["stated"], data["fork"], data["cons"]
    for v in data["validators"]:
        if v["id"] in stated["effective_balances"]:
            want = updated_effective_balance(cons, fork, v)
            compare(out, v["id"], "effective-balance", "effective_balance", stated["effective_balances"][v["id"]], want)
    sc = stated["churn"]
    if sc is not None:
        if not at_least(fork, "electra"):
            add(out, "churn", "churn-split", "warning", "stated churn is not checked: balance-based churn starts at fork electra")
        else:
            limits = churn_limits(cons, fork, data["total"])
            wants_gloas = fork == "gloas"
            if (sc["style"] == "gloas") != wants_gloas:
                have = "activation, exit, consolidation" if sc["style"] == "gloas" else "balance, activation_exit, consolidation"
                add(out, "churn", "churn-split", "warning", "stated churn uses the keys " + have + " but fork " + fork + " uses the other form; not compared")
            else:
                for k, value in sc["values"].items():
                    compare(out, "churn", "churn-split", "churn." + k, value, limits[k])
    if data["exits"]:
        epochs = exit_epochs(data)
        for vid in data["exits"]:
            if vid in stated["exit_epochs"]:
                compare(out, vid, "exit-queue", "exit_epoch", stated["exit_epochs"][vid], epochs[vid])
    sl = data["slashing"]
    if sl is not None:
        for vid in sl["slashed"]:
            want = slashing_amounts(data, vid)
            for key, fields in (("penalties", ("initial", "correlation")), ("rewards", ("whistleblower", "proposer"))):
                for f in fields:
                    if f in stated[key].get(vid, {}):
                        label = f + (" penalty" if key == "penalties" else " reward")
                        compare(out, vid, "slashing-math", label, stated[key][vid][f], want[f])
    return out
