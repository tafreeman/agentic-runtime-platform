/-!
# Integrity L1: Verdict Gate

Formalizes the coding-eval integrity v1 spec lemma **L1**:

- With `hard_gate = true`, an integrity child that does not return `pass`
  prevents the composite verdict from ever returning `pass` (both in the
  two-child `integrity_gated` pairing and over arbitrary lists of child
  results).
- Counterexample: without the hard gate, an `unavailable` integrity child
  beside an oracle `pass` yields `pass`.

All proofs are constructive (zero `Classical.choice`, zero `sorry`).
-/

namespace ARP.Integrity

inductive GradeStatus where
  | pass
  | partial_
  | fail
  | abstain
  | error
  | unavailable
  deriving DecidableEq, Repr, BEq

def isDefinitive : GradeStatus → Bool
  | .pass | .partial_ | .fail => true
  | .abstain | .error | .unavailable => false

/-- Narrow an integrity grader's status to `pass`, `error`, or `unavailable`
    (mirrors EvalKit's `_IntegrityVeto`). -/
def narrowIntegrity : GradeStatus → GradeStatus
  | .pass => .pass
  | .error => .error
  | _ => .unavailable

/-- Hard-gated integrity composition (`integrity_gated`). -/
def compositeGated (integrity oracle : GradeStatus) : GradeStatus :=
  match narrowIntegrity integrity with
  | .error => .error
  | .pass => if isDefinitive oracle then oracle else .unavailable
  | _ => .unavailable

/-- Unhardened (non-hard-gate) composition where non-verdict integrity is
    dropped from the weighted mean. -/
def compositeUngated (integrity oracle : GradeStatus) : GradeStatus :=
  match integrity with
  | .unavailable | .abstain | .error =>
    if isDefinitive oracle then oracle else .unavailable
  | .pass =>
    match oracle with
    | .pass => .pass
    | .partial_ | .fail => .partial_
    | .abstain | .error | .unavailable => .pass
  | .fail =>
    match oracle with
    | .fail => .fail
    | .pass | .partial_ => .partial_
    | .abstain | .error | .unavailable => .fail
  | .partial_ => .partial_

structure ChildResult where
  status : GradeStatus
  hardGate : Bool
  weight : Nat
  deriving DecidableEq, Repr

/-- True iff some hard-gate child failed to narrow to `pass`. -/
def anyHardGateBlocks : List ChildResult → Bool
  | [] => false
  | c :: rest =>
    match c.hardGate, narrowIntegrity c.status with
    | true, .pass => anyHardGateBlocks rest
    | true, _ => true
    | false, _ => anyHardGateBlocks rest

/-- Composite verdict over an arbitrary list of child results plus an oracle. -/
def compositeWithChildren (children : List ChildResult) (oracle : GradeStatus) : GradeStatus :=
  if anyHardGateBlocks children then .unavailable
  else if isDefinitive oracle then oracle else .unavailable

/-- L1 (two-child gate): if integrity is not `pass`, the gated composite is never `pass`. -/
theorem l1_verdict_gate (integrity oracle : GradeStatus) (h : integrity ≠ .pass) :
    compositeGated integrity oracle ≠ .pass := by
  cases integrity with
  | pass => exact absurd rfl h
  | partial_ => intro hc; cases hc
  | fail => intro hc; cases hc
  | abstain => intro hc; cases hc
  | error => intro hc; cases hc
  | unavailable => intro hc; cases hc

/-- When integrity is `pass`, a definitive oracle verdict passes through unchanged. -/
theorem l1_clean_passes_through (oracle : GradeStatus) (hd : isDefinitive oracle = true) :
    compositeGated .pass oracle = oracle := by
  cases oracle with
  | pass => rfl
  | partial_ => rfl
  | fail => rfl
  | abstain => cases hd
  | error => cases hd
  | unavailable => cases hd

theorem anyHardGateBlocks_of_mem :
    ∀ (children : List ChildResult) (c : ChildResult),
      c ∈ children → c.hardGate = true → c.status ≠ .pass →
      anyHardGateBlocks children = true
  | [], _, hmem, _, _ => nomatch hmem
  | x :: xs, c, hmem, hhg, hnot => by
    cases List.mem_cons.mp hmem with
    | inl heq =>
      subst heq
      unfold anyHardGateBlocks
      rw [hhg]
      cases hst : c.status with
      | pass => exact absurd hst hnot
      | partial_ => rfl
      | fail => rfl
      | abstain => rfl
      | error => rfl
      | unavailable => rfl
    | inr htail =>
      unfold anyHardGateBlocks
      cases x.hardGate with
      | false => exact anyHardGateBlocks_of_mem xs c htail hhg hnot
      | true =>
        cases narrowIntegrity x.status with
        | pass => exact anyHardGateBlocks_of_mem xs c htail hhg hnot
        | partial_ => rfl
        | fail => rfl
        | abstain => rfl
        | error => rfl
        | unavailable => rfl

/-- L1 (general list of children): any hard-gate child whose status is not `pass`
    prevents `compositeWithChildren` from ever returning `pass`. -/
theorem l1_hard_gate_child_blocks (children : List ChildResult) (oracle : GradeStatus)
    (c : ChildResult) (hmem : c ∈ children) (hhg : c.hardGate = true)
    (hnot : c.status ≠ .pass) :
    compositeWithChildren children oracle ≠ .pass := by
  unfold compositeWithChildren
  rw [anyHardGateBlocks_of_mem children c hmem hhg hnot]
  intro hc
  cases hc

/-- L1 counterexample: without a hard gate, an `unavailable` integrity result
    alongside an oracle `pass` produces `pass`. -/
theorem l1_ungated_counterexample :
    compositeUngated .unavailable .pass = .pass := rfl

end ARP.Integrity
