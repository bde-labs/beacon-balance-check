# beacon-balance-check

Offline recheck of synthetic Ethereum validator balances against consensus formulas.

[![Checks](https://github.com/bde-labs/beacon-balance-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/beacon-balance-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

## Quickstart

Run directly with `uvx` or install with `pipx` (Python 3.9+, zero dependencies):

```sh
# Run without installing on your own file
uvx --from git+https://github.com/bde-labs/beacon-balance-check beacon-balance-check path/to/snapshot.json

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/beacon-balance-check
beacon-balance-check path/to/snapshot.json

# Or clone the repository and run on a bundled sample
git clone https://github.com/bde-labs/beacon-balance-check.git && cd beacon-balance-check
python3 -B -m beacon_balance_check samples/valid.json
```

The bundled sample exits 0:

```
files: 1, validators: 10, errors: 0, warnings: 0
```

The command is `python3 -B -m beacon_balance_check [--json] FILE...`. `--bogus`, a missing path, or no file exits 2. Exit 1 when any finding is an error. Exit 0 otherwise.

An engineering demo on made-up data. It checks arithmetic, not staking, financial or protocol decisions. It only reads files: no chain access, no real validator indices or keys. The Gloas rows are provisional: Gloas is not scheduled on mainnet and its spec may change.

`beacon-balance-check` reads made-up Ethereum validator snapshots and the numbers a dashboard, report or script says are right, and rechecks them against the consensus specs for the fork in force: `process_effective_balance_updates` and `get_max_effective_balance` (Electra), the Electra and Gloas churn limit functions, `compute_exit_epoch_and_update_churn`, `slash_validator` and `process_slashings` (Electra and Bellatrix), and consensus-specs PR 3882. The specs are CC0; the functions are restated here in original code and the pyspec is not imported or copied.

## Use

```
python3 -B -m beacon_balance_check [--json] FILE...
```

A file has `fork` (bellatrix, capella, deneb, electra, fulu or gloas), `total_active_balance`, `validators` (`id`, `credential_prefix` 0x00, 0x01 or 0x02, `balance`, `effective_balance`) and optional `constants`, `exit_state`, `exits`, `slashing` and `stated`. All amounts are whole Gwei (never floats) and division is integer division as in the spec. Default constants are mainnet values and are listed in `model.py`; `constants` overrides known keys only.

Exit 1 if any finding is an `error`, else 0, and 2 for invalid input.

## Checks

- `effective-balance`: update only when `balance + 0.25 ETH < effective_balance` or `effective_balance + 1.25 ETH < balance` (both strict); the new value is the balance rounded down to a whole ETH, capped at 2,048 ETH for 0x02 validators from Electra and at 32 ETH otherwise. There is no floor at 32 ETH.
- `churn-split`: Electra and Fulu give the balance churn (at least 128 ETH, else total divided by 65,536, rounded down to whole ETH), the activation/exit part (capped at 256 ETH) and the rest as the consolidation part. Gloas (provisional) gives separate activation, exit and consolidation limits. A stated churn in the other fork's form is a `warning`, and before Electra it is not checked.
- `exit-queue`: `exits` are processed in order by effective balance, carrying `earliest_exit_epoch` and `exit_balance_to_consume`; Gloas uses the uncapped exit limit.
- `slashing-math`: the initial penalty is balance divided by 4,096 from Electra (32 before); the whistleblower reward is balance divided by 4,096 (512 before) and the proposer share is that times 8 divided by 64; the correlation penalty uses the per-increment form from Electra and the Bellatrix form before, chosen by `processing_epoch_fork`.

## Limits

Not modeled: pending deposits, consolidation requests, partial withdrawals, the inactivity leak, attestation and sync rewards, fork choice and chain state beyond the fields above. Before Electra the churn is validator-count based and is not modeled.

## Contributing

Bug reports and sanitized fixtures are welcome. Open an [issue](https://github.com/bde-labs/beacon-balance-check/issues) or start a [discussion](https://github.com/bde-labs/beacon-balance-check/discussions). Run `bash check` from the repository root to verify all tests offline.
