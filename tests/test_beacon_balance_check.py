import contextlib
import copy
import io
import json
import os
import unittest
from typing import Any, Dict, List, Optional, Tuple

from beacon_balance_check import cli
from beacon_balance_check.calc import churn_limits, exit_epochs, slashing_amounts, updated_effective_balance
from beacon_balance_check.checks import audit
from beacon_balance_check.load import load_snapshot
from beacon_balance_check.model import Finding, InputError

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(os.path.dirname(HERE), "samples")
NL = chr(10)
G = 10 ** 9
TOTAL_34M = 34000000 * G


def val(vid: str, prefix: str, balance: int, effective: int) -> Dict[str, Any]:
    return {"id": vid, "credential_prefix": prefix, "balance": balance, "effective_balance": effective}


def snap(validators: List[Dict[str, Any]], fork: str = "electra", total: int = TOTAL_34M, **extra: Any) -> Dict[str, Any]:
    doc: Dict[str, Any] = {"fork": fork, "total_active_balance": total, "validators": validators}
    doc.update(extra)
    return doc


def load(doc: Dict[str, Any]) -> Dict[str, Any]:
    return load_snapshot(json.dumps(doc))


def new_eb(prefix: str, balance: int, effective: int, fork: str = "electra") -> int:
    data = load(snap([val("v", prefix, balance, effective)], fork))
    return updated_effective_balance(data["cons"], fork, data["validators"][0])


def finds(doc: Dict[str, Any]) -> List[Finding]:
    return audit(load(doc))


def msgs(doc: Dict[str, Any]) -> List[str]:
    return [f.message for f in finds(doc)]


def bad(doc: Any) -> str:
    try:
        load_snapshot(doc if isinstance(doc, str) else json.dumps(doc))
    except InputError as exc:
        return str(exc)
    return "NO ERROR"


def run(argv: List[str], data: Optional[Dict[str, bytes]] = None) -> Tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()

    def reader(path: str) -> bytes:
        if data is None or path not in data:
            raise OSError(path)
        return data[path]

    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv, reader if data is not None else None)
    return code, out.getvalue(), err.getvalue()


def run_doc(doc: Dict[str, Any], flags: Optional[List[str]] = None) -> Tuple[int, str, str]:
    return run((flags or []) + ["t.json"], {"t.json": json.dumps(doc).encode()})


def sample(name: str) -> Tuple[int, str, str]:
    return run([os.path.join(SAMPLES, name)])


def queue(fork: str, exits: List[Tuple[str, int]], state: Optional[Dict[str, int]] = None, total: int = TOTAL_34M) -> Dict[str, int]:
    st = state or {"current_epoch": 100, "earliest_exit_epoch": 100, "exit_balance_to_consume": 0}
    vals = [val(vid, "0x02", amount, amount) for vid, amount in exits]
    return exit_epochs(load(snap(vals, fork, total, exit_state=st, exits=[vid for vid, _ in exits])))


def slash(fork: str, pfork: str, effective: int, total: int = TOTAL_34M, slashed_sum: int = 6464 * G) -> Dict[str, int]:
    doc = snap([val("s", "0x01", effective, effective)], fork, total, constants={"MAX_EFFECTIVE_BALANCE": 2048 * G}, slashing={"slashed": ["s"], "slashings_sum": slashed_sum, "processing_epoch_fork": pfork})
    return slashing_amounts(load(doc), "s")


class EffectiveBalanceTests(unittest.TestCase):
    def test_hysteresis_down_0x01(self) -> None:
        self.assertEqual(new_eb("0x01", 31740000000, 32 * G), 31 * G)

    def test_hysteresis_down_boundary_strict(self) -> None:
        self.assertEqual(new_eb("0x01", 31750000000, 32 * G), 32 * G)

    def test_hysteresis_up_boundary_strict_0x02(self) -> None:
        self.assertEqual(new_eb("0x02", 33250000000, 32 * G), 32 * G)
        self.assertEqual(new_eb("0x02", 33260000000, 32 * G), 33 * G)

    def test_0x01_capped_at_32(self) -> None:
        self.assertEqual(new_eb("0x01", 40 * G, 31 * G), 32 * G)

    def test_0x02_capped_at_2048_and_falls(self) -> None:
        self.assertEqual(new_eb("0x02", 2040 * G, 2048 * G), 2040 * G)
        self.assertEqual(new_eb("0x02", 3000 * G, 2000 * G), 2048 * G)

    def test_no_floor_at_32(self) -> None:
        self.assertEqual(new_eb("0x01", 30500000000, 32 * G), 30 * G)
        self.assertEqual(new_eb("0x02", 30500000000, 32 * G), 30 * G)

    def test_pre_electra_caps_every_credential_at_32(self) -> None:
        self.assertEqual(new_eb("0x01", 40 * G, 31 * G, "deneb"), 32 * G)
        self.assertIn("0x02 credentials need fork electra or later", bad(snap([val("v", "0x02", 40 * G, 31 * G)], "deneb")))

    def test_stated_effective_balance_mismatch(self) -> None:
        doc = snap([val("a", "0x01", 31740000000, 32 * G), val("b", "0x01", 31750000000, 32 * G)], stated={"effective_balances": {"a": 32 * G, "b": 32 * G}})
        found = finds(doc)
        self.assertEqual([(f.where, f.check, f.severity) for f in found], [("a", "effective-balance", "error")])
        self.assertEqual(found[0].message, "effective_balance stated 32000000000, expected 31000000000")


class ChurnTests(unittest.TestCase):
    def limits(self, fork: str, total: int) -> Dict[str, int]:
        return churn_limits(load(snap([], fork, total))["cons"], fork, total)

    def test_churn_split_34m(self) -> None:
        self.assertEqual(self.limits("electra", TOTAL_34M), {"balance": 518 * G, "activation_exit": 256 * G, "consolidation": 262 * G})
        self.assertEqual(self.limits("fulu", TOTAL_34M), self.limits("electra", TOTAL_34M))

    def test_churn_small_network_zero_consolidation(self) -> None:
        self.assertEqual(self.limits("electra", 8000000 * G), {"balance": 128 * G, "activation_exit": 128 * G, "consolidation": 0})

    def test_gloas_churn_split(self) -> None:
        self.assertEqual(self.limits("gloas", TOTAL_34M), {"activation": 256 * G, "exit": 1037 * G, "consolidation": 518 * G})

    def test_stated_churn_mismatch_and_style_warning(self) -> None:
        wrong = {"balance": 518 * G, "activation_exit": 256 * G, "consolidation": 518 * G}
        self.assertEqual(msgs(snap([], stated={"churn": wrong})), ["churn.consolidation stated 518000000000, expected 262000000000"])
        gloas_style = {"activation": 256 * G, "exit": 1037 * G, "consolidation": 518 * G}
        found = finds(snap([], stated={"churn": gloas_style}))
        self.assertEqual([(f.check, f.severity) for f in found], [("churn-split", "warning")])
        self.assertEqual(finds(snap([], "gloas", stated={"churn": gloas_style})), [])
        self.assertEqual([f.severity for f in finds(snap([], "gloas", stated={"churn": wrong}))], ["warning"])
        self.assertEqual([f.severity for f in finds(snap([], "capella", stated={"churn": wrong}))], ["warning"])


class ExitQueueTests(unittest.TestCase):
    def test_exit_queue_2048_takes_7_more_epochs(self) -> None:
        self.assertEqual(queue("electra", [("g", 2048 * G)]), {"g": 112})
        self.assertEqual(queue("electra", [("g", 256 * G)]), {"g": 105})
        self.assertEqual(queue("electra", [("g", 257 * G)]), {"g": 106})
        self.assertEqual(queue("gloas", [("g", 2048 * G)]), {"g": 106})

    def test_exit_queue_carries_leftover(self) -> None:
        self.assertEqual(queue("electra", [("g", 2048 * G), ("h", 32 * G)]), {"g": 112, "h": 113})
        self.assertEqual(queue("electra", [("a", 100 * G), ("b", 100 * G), ("c", 100 * G)]), {"a": 105, "b": 105, "c": 106})
        self.assertEqual(queue("gloas", [("g", 2048 * G), ("h", 32 * G)]), {"g": 106, "h": 107})

    def test_exit_state_in_the_future_is_kept(self) -> None:
        state = {"current_epoch": 100, "earliest_exit_epoch": 120, "exit_balance_to_consume": 50 * G}
        self.assertEqual(queue("electra", [("a", 40 * G), ("b", 40 * G)], state), {"a": 120, "b": 121})

    def test_stated_exit_epoch_mismatch(self) -> None:
        state = {"current_epoch": 100, "earliest_exit_epoch": 100, "exit_balance_to_consume": 0}
        doc = snap([val("g", "0x02", 2048 * G, 2048 * G)], exit_state=state, exits=["g"], stated={"exit_epochs": {"g": 111}})
        self.assertEqual(msgs(doc), ["exit_epoch stated 111, expected 112"])


class SlashingTests(unittest.TestCase):
    def test_initial_penalty_electra_vs_bellatrix(self) -> None:
        self.assertEqual(slash("electra", "electra", 2048 * G)["initial"], 500000000)
        self.assertEqual(slash("bellatrix", "bellatrix", 2048 * G)["initial"], 64 * G)
        self.assertEqual(slash("gloas", "gloas", 32 * G)["initial"], 7812500)

    def test_whistleblower_proposer_split(self) -> None:
        electra = slash("electra", "electra", 32 * G)
        self.assertEqual((electra["whistleblower"], electra["proposer"]), (7812500, 976562))
        old = slash("deneb", "deneb", 32 * G)
        self.assertEqual((old["whistleblower"], old["proposer"]), (62500000, 7812500))

    def test_correlation_penalty_electra_32_nonzero(self) -> None:
        self.assertEqual(slash("electra", "electra", 32 * G)["correlation"], 18251264)
        self.assertEqual(slash("electra", "electra", 2048 * G)["correlation"], 1168080896)

    def test_correlation_penalty_bellatrix_32_zero(self) -> None:
        self.assertEqual(slash("bellatrix", "bellatrix", 32 * G)["correlation"], 0)
        self.assertEqual(slash("bellatrix", "electra", 32 * G)["correlation"], 18251264)
        self.assertEqual(slash("electra", "electra", 32 * G, slashed_sum=0)["correlation"], 0)

    def test_correlation_is_capped_at_the_total(self) -> None:
        full = slash("electra", "electra", 32 * G, total=100 * G, slashed_sum=90 * G)
        self.assertEqual(full["correlation"], 32 * G)

    def test_stated_slashing_mismatch(self) -> None:
        doc = snap([val("s", "0x01", 32 * G, 32 * G)], slashing={"slashed": ["s"], "slashings_sum": 6464 * G, "processing_epoch_fork": "electra"}, stated={"penalties": {"s": {"initial": 1000000000, "correlation": 18251264}}, "rewards": {"s": {"whistleblower": 7812500, "proposer": 976563}}})
        self.assertEqual(msgs(doc), ["initial penalty stated 1000000000, expected 7812500", "proposer reward stated 976563, expected 976562"])


class InputTests(unittest.TestCase):
    def test_bad_values(self) -> None:
        base = [val("a", "0x01", 1, 1)]
        self.assertEqual(bad(snap(base, "pectra")), "fork: must be one of bellatrix, capella, deneb, electra, fulu, gloas")
        self.assertEqual(bad(snap([val("a", "0x01", -1, 1)])), "validators[0].balance: must not be negative")
        self.assertEqual(bad(snap([val("a", "0x01", 1.5, 1)])), "validators[0].balance: must be a whole number")
        self.assertEqual(bad(snap([val("a", "0x01", True, 1)])), "validators[0].balance: must be a whole number")
        self.assertEqual(bad(snap([val("a", "0x01", 2 ** 64, 1)])), "validators[0].balance: must be below 2^64")
        self.assertEqual(bad(snap([val("a", "0x03", 1, 1)])), "validators[0].credential_prefix: must be one of 0x00, 0x01, 0x02")
        self.assertEqual(bad(snap([val("a", "0x01", 1, 1), val("a", "0x01", 1, 1)])), "validators[1]: duplicate id")
        self.assertEqual(bad(snap(base, total=5)), "total_active_balance: must be at least one effective balance increment")
        self.assertEqual(bad(snap(base, unknown=1)), "file: unknown key unknown")
        self.assertEqual(bad({"fork": "electra"}), "file: missing key total_active_balance")
        self.assertEqual(bad("[1]"), "file: must be an object")

    def test_effective_balance_above_cap_is_exit_2(self) -> None:
        self.assertEqual(bad(snap([val("a", "0x01", 40 * G, 33 * G)])), "validators[0]: effective_balance is above the cap for its credential prefix")
        self.assertEqual(bad(snap([val("a", "0x00", 40 * G, 32 * G + 1)])), "validators[0]: effective_balance is above the cap for its credential prefix")
        self.assertEqual(bad(snap([val("a", "0x02", 40 * G, 2049 * G)])), "validators[0]: effective_balance is above the cap for its credential prefix")
        self.assertEqual(bad(snap([val("a", "0x02", 40 * G, 2048 * G)])), "NO ERROR")

    def test_unknown_ids_are_exit_2(self) -> None:
        base = [val("a", "0x01", 1, 1)]
        state = {"current_epoch": 1, "earliest_exit_epoch": 1, "exit_balance_to_consume": 0}
        self.assertEqual(bad(snap(base, exit_state=state, exits=["zz"])), "exits[0]: unknown validator zz")
        self.assertEqual(bad(snap(base, stated={"effective_balances": {"zz": 1}})), "stated.effective_balances: unknown validator zz")
        self.assertEqual(bad(snap(base, slashing={"slashed": ["zz"], "slashings_sum": 0, "processing_epoch_fork": "electra"})), "slashing.slashed: unknown validator zz")

    def test_exit_and_slashing_rules(self) -> None:
        base = [val("a", "0x01", 1, 1)]
        state = {"current_epoch": 1, "earliest_exit_epoch": 1, "exit_balance_to_consume": 0}
        self.assertEqual(bad(snap(base, exits=["a"])), "exits: need exit_state")
        self.assertEqual(bad(snap(base, exit_state=state, exits=["a", "a"])), "exits: duplicate id")
        self.assertEqual(bad(snap(base, "deneb", exit_state=state)), "exit_state: needs fork electra or later")
        self.assertEqual(bad(snap(base, exit_state=state, stated={"exit_epochs": {"a": 1}})), "stated.exit_epochs: validator a is not in exits")
        self.assertEqual(bad(snap(base, stated={"penalties": {"a": {"initial": 1}}})), "stated.penalties: validator a is not in slashing.slashed")
        self.assertEqual(bad(snap(base, "electra", slashing={"slashed": ["a"], "slashings_sum": 0, "processing_epoch_fork": "deneb"})), "slashing: processing_epoch_fork is before fork")
        self.assertEqual(bad(snap(base, "electra", constants={"MAX_SEED_LOOKAHEAD": -1})), "constants.MAX_SEED_LOOKAHEAD: must not be negative")
        self.assertEqual(bad(snap(base, constants={"CHURN_LIMIT_QUOTIENT": 0})), "constants.CHURN_LIMIT_QUOTIENT: must be above 0")
        self.assertEqual(bad(snap(base, constants={"NOPE": 1})), "constants: unknown key NOPE")

    def test_zero_exit_churn_is_exit_2(self) -> None:
        doc = snap([val("a", "0x02", 5 * G, 5 * G)], total=2 * G, exit_state={"current_epoch": 1, "earliest_exit_epoch": 1, "exit_balance_to_consume": 0}, exits=["a"], constants={"MIN_PER_EPOCH_CHURN_LIMIT_ELECTRA": 0})
        self.assertEqual(bad(doc), "exits: the exit churn limit is 0")

    def test_constants_override_defaults(self) -> None:
        doc = snap([val("a", "0x01", 31600000000, 32 * G)], constants={"HYSTERESIS_DOWNWARD_MULTIPLIER": 2})
        data = load(doc)
        self.assertEqual(updated_effective_balance(data["cons"], "electra", data["validators"][0]), 32 * G)
        plain = load(snap([val("a", "0x01", 31600000000, 32 * G)]))
        self.assertEqual(updated_effective_balance(plain["cons"], "electra", plain["validators"][0]), 31 * G)

    def test_file_errors(self) -> None:
        self.assertEqual(run(["a"], {"a": bytes([255, 254])}), (2, "", "error: a: not valid UTF-8" + NL))
        self.assertEqual(run(["a"], {"a": b"x" * 1000001}), (2, "", "error: a: larger than 1000000 bytes" + NL))
        self.assertEqual(run(["b"], {"a": b"{}"}), (2, "", "error: b: cannot read file" + NL))
        self.assertEqual(run(["a"], {"a": b"{"}), (2, "", "error: a: invalid JSON" + NL))

    def test_usage_errors(self) -> None:
        for argv in ([], ["--bogus"], [""], ["--json"], ["--json", "--json", "a"]):
            self.assertEqual(run(argv, {"a": b"{}"}), (2, "", "error: expected [--json] FILE..." + NL))


class CliTests(unittest.TestCase):
    def test_cli_clean_sample_exit_0(self) -> None:
        self.assertEqual(sample("valid.json"), (0, "files: 1, validators: 10, errors: 0, warnings: 0" + NL, ""))

    def test_cli_drift_sample_exit_1(self) -> None:
        code, out, err = sample("fail.json")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("fail.json:a effective-balance error: effective_balance stated 32000000000, expected 31000000000", out)
        self.assertTrue(out.endswith("files: 1, validators: 10, errors: 7, warnings: 0" + NL))

    def test_json_output(self) -> None:
        with open(os.path.join(SAMPLES, "fail.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        code, out, err = run_doc(doc, ["--json"])
        self.assertEqual((code, err), (1, ""))
        data = json.loads(out)
        self.assertEqual((data["files"], data["validators"], data["errors"], data["warnings"]), (1, 10, 7, 0))
        self.assertEqual(data["findings"][0], {"check": "effective-balance", "file": "t.json", "message": "effective_balance stated 32000000000, expected 31000000000", "severity": "error", "where": "a"})

    def test_output_is_ascii_and_files_are_counted(self) -> None:
        odd = chr(233) + ".json"
        doc = json.dumps(copy.deepcopy(snap([val("a", "0x01", 1, 1)]))).encode()
        code, out, err = run([odd, odd], {odd: doc})
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "files: 2, validators: 2, errors: 0, warnings: 0" + NL)
        self.assertEqual(run([odd], {})[2], "error: ?.json: cannot read file" + NL)


if __name__ == "__main__":
    unittest.main()
