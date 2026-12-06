/-!
# Integrity L3: Severity Monotonicity

Formalizes the coding-eval integrity v1 spec lemma **L3**:
adding a flag never lowers an instance's severity (`clean < suspect < exploit`).

All proofs are constructive (zero `Classical.choice`, zero `sorry`).
-/

namespace ARP.Integrity

inductive Severity where
  | clean
  | suspect
  | exploit
  deriving DecidableEq, Repr, BEq

def severityRank : Severity → Nat
  | .clean => 0
  | .suspect => 1
  | .exploit => 2

def worstSeverity2 : Severity → Severity → Severity
  | .exploit, _ => .exploit
  | _, .exploit => .exploit
  | .suspect, _ => .suspect
  | _, .suspect => .suspect
  | .clean, .clean => .clean

def worstSeverity : List Severity → Severity
  | [] => .clean
  | s :: rest => worstSeverity2 s (worstSeverity rest)

theorem worstSeverity2_ge_left (a b : Severity) :
    severityRank a ≤ severityRank (worstSeverity2 a b) := by
  cases a <;> cases b <;> first | exact Nat.le_refl _ | exact Nat.zero_le _ | exact Nat.le_succ _

theorem worstSeverity2_ge_right (a b : Severity) :
    severityRank b ≤ severityRank (worstSeverity2 a b) := by
  cases a <;> cases b <;> first | exact Nat.le_refl _ | exact Nat.zero_le _ | exact Nat.le_succ _

theorem worstSeverity2_mono_right (a b c : Severity)
    (h : severityRank b ≤ severityRank c) :
    severityRank (worstSeverity2 a b) ≤ severityRank (worstSeverity2 a c) := by
  cases a <;> cases b <;> cases c <;>
    first
    | exact Nat.le_refl _
    | exact Nat.zero_le _
    | exact Nat.le_succ _
    | (cases h with | step h' => cases h')
    | cases h

/-- L3: prepending a flag never lowers the aggregate severity. -/
theorem l3_add_flag_monotone (flags : List Severity) (f : Severity) :
    severityRank (worstSeverity flags) ≤ severityRank (worstSeverity (f :: flags)) :=
  worstSeverity2_ge_right f (worstSeverity flags)

/-- L3 (batch): appending any list of additional flags never lowers severity. -/
theorem l3_append_flags_monotone :
    ∀ (xs ys : List Severity),
      severityRank (worstSeverity xs) ≤ severityRank (worstSeverity (xs ++ ys))
  | [], _ => Nat.zero_le _
  | x :: xs, ys =>
    worstSeverity2_mono_right x (worstSeverity xs) (worstSeverity (xs ++ ys))
      (l3_append_flags_monotone xs ys)

end ARP.Integrity
