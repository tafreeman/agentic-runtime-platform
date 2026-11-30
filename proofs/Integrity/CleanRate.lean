import Integrity.Severity

/-!
# Integrity L2: Clean Pass Rate

Formalizes the coding-eval integrity v1 spec lemma **L2**:
flagging only moves samples from passed to unavailable/not-clean, so
`clean_passed ≤ raw_passed ≤ total`, the denominator (`xs.length`) never
changes, and `clean_pass_rate ≤ raw_pass_rate`.

All proofs are constructive over `Nat` (zero `Classical.choice`, zero `sorry`).
-/

namespace ARP.Integrity

structure SampleOutcome where
  rawPassed : Bool
  severity : Severity
  deriving DecidableEq, Repr

def rawPassedCount : List SampleOutcome → Nat
  | [] => 0
  | s :: rest => (if s.rawPassed then 1 else 0) + rawPassedCount rest

def cleanPassedCount : List SampleOutcome → Nat
  | [] => 0
  | s :: rest =>
    (match s.rawPassed, s.severity with
     | true, .clean => 1
     | _, _ => 0) + cleanPassedCount rest

def applyFlag (s : SampleOutcome) (flag : Severity) : SampleOutcome :=
  { s with severity := worstSeverity2 s.severity flag }

/-- L2 (count inequality): `clean_passed ≤ raw_passed` for every batch. -/
theorem l2_clean_le_raw :
    ∀ (xs : List SampleOutcome), cleanPassedCount xs ≤ rawPassedCount xs
  | [] => Nat.le_refl 0
  | ⟨rp, sv⟩ :: rest => by
    have ih := l2_clean_le_raw rest
    cases rp <;> cases sv <;>
      first
      | exact Nat.add_le_add (Nat.le_refl _) ih
      | exact Nat.add_le_add (Nat.zero_le _) ih

/-- `raw_passed ≤ total` for every batch. -/
theorem l2_raw_le_total :
    ∀ (xs : List SampleOutcome), rawPassedCount xs ≤ xs.length
  | [] => Nat.le_refl 0
  | s :: rest => by
    unfold rawPassedCount
    have ih := l2_raw_le_total rest
    cases s.rawPassed with
    | false =>
      change 0 + rawPassedCount rest ≤ rest.length + 1
      rw [Nat.zero_add]
      exact Nat.le_trans ih (Nat.le_succ rest.length)
    | true =>
      change 1 + rawPassedCount rest ≤ rest.length + 1
      rw [Nat.add_comm 1 (rawPassedCount rest)]
      exact Nat.add_le_add_right ih 1

/-- L2 (denominator invariance): flagging every sample leaves `total` unchanged. -/
theorem l2_flagging_preserves_denominator :
    ∀ (xs : List SampleOutcome) (f : SampleOutcome → Severity),
      (xs.map fun s => applyFlag s (f s)).length = xs.length
  | [], _ => rfl
  | _ :: rest, f => congrArg Nat.succ (l2_flagging_preserves_denominator rest f)

/-- L2 (monotonicity under additional flagging): flagging samples can only
    reduce or preserve `clean_passed`, never raise it. -/
theorem l2_flagging_never_increases_clean :
    ∀ (xs : List SampleOutcome) (f : SampleOutcome → Severity),
      cleanPassedCount (xs.map fun s => applyFlag s (f s)) ≤ cleanPassedCount xs
  | [], _ => Nat.le_refl 0
  | ⟨rp, sv⟩ :: rest, f => by
    have ih := l2_flagging_never_increases_clean rest f
    show cleanPassedCount
        (applyFlag ⟨rp, sv⟩ (f ⟨rp, sv⟩) :: rest.map fun s => applyFlag s (f s)) ≤
      cleanPassedCount (⟨rp, sv⟩ :: rest)
    generalize f ⟨rp, sv⟩ = fl
    cases rp <;> cases sv <;> cases fl <;>
      first
      | exact Nat.add_le_add (Nat.le_refl _) ih
      | exact Nat.add_le_add (Nat.zero_le _) ih

/-- L2 (cross-multiplied rate inequality): `clean_pass_rate ≤ raw_pass_rate`
    over the shared denominator `xs.length`. -/
theorem l2_clean_rate_le_raw_rate (xs : List SampleOutcome) :
    cleanPassedCount xs * xs.length ≤ rawPassedCount xs * xs.length :=
  Nat.mul_le_mul_right xs.length (l2_clean_le_raw xs)

end ARP.Integrity
