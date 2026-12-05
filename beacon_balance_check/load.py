import json
from typing import Any, Dict, List, Sequence

from .calc import exit_epochs
from .model import DEFAULTS, FORKS, MAX_ITEMS, MUST_BE_POSITIVE, U64, InputError, at_least

CREDENTIALS = ("0x00", "0x01", "0x02")
STATED_KEYS = ("effective_balances", "churn", "exit_epochs", "penalties", "rewards")
ELECTRA_CHURN = ("balance", "activation_exit", "consolidation")
GLOAS_CHURN = ("activation", "exit", "consolidation")


def read_text(raw: bytes, limit: int) -> str:
    if len(raw) > limit:
        raise InputError("larger than " + str(limit) + " bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not valid UTF-8")


def bad(where: str, why: str) -> InputError:
    return InputError(where + ": " + why)


def obj(v: Any, where: str, required: Sequence[str], optional: Sequence[str] = ()) -> Dict[str, Any]:
    if not isinstance(v, dict):
        raise bad(where, "must be an object")
    for k in required:
        if k not in v:
            raise bad(where, "missing key " + k)
    for k in v:
        if k not in required and k not in optional:
            raise bad(where, "unknown key " + str(k)[:40])
    return dict(v)


def items(v: Any, where: str) -> List[Any]:
    if not isinstance(v, list):
        raise bad(where, "must be a list")
    if len(v) > MAX_ITEMS:
        raise bad(where, "more than " + str(MAX_ITEMS) + " items")
    return v


def gwei(v: Any, where: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise bad(where, "must be a whole number")
    if v < 0:
        raise bad(where, "must not be negative")
    if v >= U64:
        raise bad(where, "must be below 2^64")
    return v


def name(v: Any, where: str) -> str:
    if not isinstance(v, str) or v == "" or len(v) > 64 or not v.isascii() or not v.isprintable():
        raise bad(where, "must be a short ASCII name")
    return v


def choice(v: Any, where: str, allowed: Sequence[str]) -> str:
    if not isinstance(v, str) or v not in allowed:
        raise bad(where, "must be one of " + ", ".join(allowed))
    return v


def known(v: Any, where: str, ids: Dict[str, Any], what: str) -> str:
    key = name(v, where)
    if key not in ids:
        raise bad(where, "unknown " + what + " " + key)
    return key


def id_map(v: Any, where: str, ids: Dict[str, Any], what: str) -> Dict[str, Any]:
    if not isinstance(v, dict):
        raise bad(where, "must be an object")
    for k in v:
        known(k, where, ids, what)
    return v


def load_snapshot(text: str) -> Dict[str, Any]:
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raise InputError("invalid JSON")
    top = obj(raw, "file", ("fork", "total_active_balance", "validators"), ("constants", "exit_state", "exits", "slashing", "stated"))
    fork = choice(top["fork"], "fork", FORKS)
    cons = dict(DEFAULTS)
    over = top.get("constants", {})
    if not isinstance(over, dict):
        raise bad("constants", "must be an object")
    for k, v in over.items():
        if k not in DEFAULTS:
            raise bad("constants", "unknown key " + str(k)[:40])
        cons[k] = gwei(v, "constants." + k)
        if k in MUST_BE_POSITIVE and cons[k] == 0:
            raise bad("constants." + k, "must be above 0")
    total = gwei(top["total_active_balance"], "total_active_balance")
    if total < cons["EFFECTIVE_BALANCE_INCREMENT"]:
        raise bad("total_active_balance", "must be at least one effective balance increment")
    vals: List[Dict[str, Any]] = []
    vmap: Dict[str, Dict[str, Any]] = {}
    for i, rv in enumerate(items(top["validators"], "validators")):
        w = "validators[" + str(i) + "]"
        v = obj(rv, w, ("id", "credential_prefix", "balance", "effective_balance"))
        v["id"] = name(v["id"], w + ".id")
        if v["id"] in vmap:
            raise bad(w, "duplicate id")
        v["credential_prefix"] = choice(v["credential_prefix"], w + ".credential_prefix", CREDENTIALS)
        v["balance"] = gwei(v["balance"], w + ".balance")
        v["effective_balance"] = gwei(v["effective_balance"], w + ".effective_balance")
        compounding = v["credential_prefix"] == "0x02"
        if compounding and not at_least(fork, "electra"):
            raise bad(w, "0x02 credentials need fork electra or later")
        cap = cons["MAX_EFFECTIVE_BALANCE_ELECTRA"] if compounding else cons["MAX_EFFECTIVE_BALANCE"]
        if v["effective_balance"] > cap:
            raise bad(w, "effective_balance is above the cap for its credential prefix")
        vals.append(v)
        vmap[v["id"]] = v
    es = top.get("exit_state")
    state = None
    if es is not None:
        eo = obj(es, "exit_state", ("current_epoch", "earliest_exit_epoch", "exit_balance_to_consume"))
        state = {k: gwei(eo[k], "exit_state." + k) for k in eo}
        if not at_least(fork, "electra"):
            raise bad("exit_state", "needs fork electra or later")
    exits: List[str] = []
    for i, e in enumerate(items(top.get("exits", []), "exits")):
        exits.append(known(e, "exits[" + str(i) + "]", vmap, "validator"))
    if len(set(exits)) != len(exits):
        raise bad("exits", "duplicate id")
    if exits and state is None:
        raise bad("exits", "need exit_state")
    sl = top.get("slashing")
    slashing = None
    if sl is not None:
        so = obj(sl, "slashing", ("slashed", "slashings_sum", "processing_epoch_fork"))
        slashed = [known(e, "slashing.slashed", vmap, "validator") for e in items(so["slashed"], "slashing.slashed")]
        if len(set(slashed)) != len(slashed):
            raise bad("slashing.slashed", "duplicate id")
        pfork = choice(so["processing_epoch_fork"], "slashing.processing_epoch_fork", FORKS)
        if FORKS.index(pfork) < FORKS.index(fork):
            raise bad("slashing", "processing_epoch_fork is before fork")
        slashing = {"slashed": slashed, "sum": gwei(so["slashings_sum"], "slashing.slashings_sum"), "pfork": pfork}
    st = obj(top.get("stated", {}), "stated", (), STATED_KEYS)
    stated: Dict[str, Any] = {"effective_balances": {}, "churn": None, "exit_epochs": {}, "penalties": {}, "rewards": {}}
    for k, v in id_map(st.get("effective_balances", {}), "stated.effective_balances", vmap, "validator").items():
        stated["effective_balances"][k] = gwei(v, "stated.effective_balances." + k)
    if st.get("churn") is not None:
        c = st["churn"]
        if isinstance(c, dict) and set(c) == set(GLOAS_CHURN):
            style = "gloas"
        else:
            style = "electra"
        keys = GLOAS_CHURN if style == "gloas" else ELECTRA_CHURN
        co = obj(c, "stated.churn", keys)
        stated["churn"] = {"style": style, "values": {k: gwei(co[k], "stated.churn." + k) for k in keys}}
    for k, v in id_map(st.get("exit_epochs", {}), "stated.exit_epochs", vmap, "validator").items():
        if k not in exits:
            raise bad("stated.exit_epochs", "validator " + k + " is not in exits")
        stated["exit_epochs"][k] = gwei(v, "stated.exit_epochs." + k)
    for key, fields in (("penalties", ("initial", "correlation")), ("rewards", ("whistleblower", "proposer"))):
        for k, v in id_map(st.get(key, {}), "stated." + key, vmap, "validator").items():
            if slashing is None or k not in slashing["slashed"]:
                raise bad("stated." + key, "validator " + k + " is not in slashing.slashed")
            o = obj(v, "stated." + key + "." + k, (), fields)
            stated[key][k] = {f: gwei(o[f], "stated." + key + "." + k + "." + f) for f in o}
    data = {"fork": fork, "cons": cons, "total": total, "validators": vals, "vmap": vmap, "state": state, "exits": exits, "slashing": slashing, "stated": stated}
    if exits:
        try:
            exit_epochs(data)
        except ValueError:
            raise bad("exits", "the exit churn limit is 0")
    return data
