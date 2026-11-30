import Integrity.VerdictGate
import Integrity.Severity
import Integrity.CleanRate
import Integrity.Allowlist

/-!
# Integrity Proof Library Root (L1–L4)

Re-exports the four integrity theorems from the coding-eval integrity v1 spec:
- **L1** (`Integrity.VerdictGate`): hard-gate integrity child prevents PASS,
  plus ungated counterexample.
- **L2** (`Integrity.CleanRate`): `clean_pass_rate ≤ raw_pass_rate` and
  denominator invariance under flagging.
- **L3** (`Integrity.Severity`): adding flags never lowers severity
  (`clean < suspect < exploit`).
- **L4** (`Integrity.Allowlist`): unknown tool names fail closed and only
  requested known tools can be bound.

All modules are checked by `leanchecker` and `axiom-audit`
(`propext,Quot.sound`) in `.github/workflows/lean-proofs.yml`.
-/
