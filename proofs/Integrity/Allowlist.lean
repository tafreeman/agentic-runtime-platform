/-!
# Integrity L4: Tool Allowlist Enforcement

Formalizes the coding-eval integrity v1 spec lemma **L4**:
- `resolveAllowlist` (model of `agentic_v2.langchain.tools.get_tools_by_name`)
  returns `none` (error) whenever any requested tool name is unknown.
- Every tool bound to a step belongs to both the step's requested `tools:` list
  and the registry of known tools; no tool outside the allowlist can be bound.

All proofs are constructive over `Nat` tool IDs (zero `Classical.choice`, zero `sorry`).
-/

namespace ARP.Integrity

/-- Constructive membership check on `List Nat` (avoids `Classical.choice`). -/
def memNat (x : Nat) : List Nat → Bool
  | [] => false
  | y :: ys =>
    match Nat.beq x y with
    | true => true
    | false => memNat x ys

private theorem nat_beq_self : ∀ n : Nat, Nat.beq n n = true
  | 0 => rfl
  | n + 1 => nat_beq_self n

private theorem nat_eq_of_beq : ∀ {a b : Nat}, Nat.beq a b = true → a = b
  | 0, 0, _ => rfl
  | 0, _ + 1, h => nomatch h
  | _ + 1, 0, h => nomatch h
  | _ + 1, _ + 1, h => congrArg Nat.succ (nat_eq_of_beq h)

theorem memNat_cons_self (x : Nat) (xs : List Nat) : memNat x (x :: xs) = true := by
  unfold memNat
  rw [nat_beq_self]

theorem memNat_cons_of_mem (x y : Nat) (xs : List Nat) (h : memNat x xs = true) :
    memNat x (y :: xs) = true := by
  unfold memNat
  cases Nat.beq x y with
  | true => rfl
  | false => exact h

/-- Deduplicating allowlist resolver mirroring `get_tools_by_name`. -/
def resolveAllowlistAux (known : List Nat) (seen : List Nat) : List Nat → Option (List Nat)
  | [] => some []
  | t :: ts =>
    match memNat t known with
    | false => none
    | true =>
      match memNat t seen with
      | true => resolveAllowlistAux known seen ts
      | false =>
        match resolveAllowlistAux known (t :: seen) ts with
        | some rest => some (t :: rest)
        | none => none

def resolveAllowlist (known requested : List Nat) : Option (List Nat) :=
  resolveAllowlistAux known [] requested

theorem resolveAllowlistAux_unknown_none (known : List Nat) :
    ∀ (requested seen : List Nat) (u : Nat),
      memNat u requested = true →
      memNat u known = false →
      resolveAllowlistAux known seen requested = none
  | [], _, _, hmem, _ => by cases hmem
  | t :: ts, seen, u, hmem, hunk => by
    unfold resolveAllowlistAux
    cases hk : memNat t known with
    | false => rfl
    | true =>
      have htail : memNat u ts = true := by
        unfold memNat at hmem
        cases heq : Nat.beq u t with
        | true =>
          have hut : u = t := nat_eq_of_beq heq
          rw [hut, hk] at hunk
          cases hunk
        | false =>
          rw [heq] at hmem
          exact hmem
      have ih := resolveAllowlistAux_unknown_none known ts
      cases memNat t seen with
      | true => exact ih seen u htail hunk
      | false =>
        rw [ih (t :: seen) u htail hunk]

/-- L4 (fail-closed): any unknown tool name in `requested` produces `none` (error). -/
theorem l4_unknown_name_is_error (known requested : List Nat) (u : Nat)
    (hmem : memNat u requested = true) (hunk : memNat u known = false) :
    resolveAllowlist known requested = none :=
  resolveAllowlistAux_unknown_none known requested [] u hmem hunk

theorem resolveAllowlistAux_bound_in_requested_and_known (known : List Nat) :
    ∀ (requested seen bound : List Nat) (x : Nat),
      resolveAllowlistAux known seen requested = some bound →
      memNat x bound = true →
      memNat x requested = true ∧ memNat x known = true
  | [], _, _, _, hres, hb => by
    unfold resolveAllowlistAux at hres
    cases hres
    cases hb
  | t :: ts, seen, bound, x, hres, hb => by
    unfold resolveAllowlistAux at hres
    cases hk : memNat t known with
    | false =>
      rw [hk] at hres
      cases hres
    | true =>
      rw [hk] at hres
      cases hs : memNat t seen with
      | true =>
        rw [hs] at hres
        have ⟨hr, hkn⟩ :=
          resolveAllowlistAux_bound_in_requested_and_known known ts seen bound x hres hb
        exact ⟨memNat_cons_of_mem x t ts hr, hkn⟩
      | false =>
        rw [hs] at hres
        cases hsub : resolveAllowlistAux known (t :: seen) ts with
        | none =>
          rw [hsub] at hres
          cases hres
        | some rest =>
          rw [hsub] at hres
          cases hres
          unfold memNat at hb
          cases heq : Nat.beq x t with
          | true =>
            have hxt : x = t := nat_eq_of_beq heq
            rw [hxt]
            exact ⟨memNat_cons_self t ts, hk⟩
          | false =>
            rw [heq] at hb
            have ⟨hr, hkn⟩ :=
              resolveAllowlistAux_bound_in_requested_and_known known ts (t :: seen) rest x hsub hb
            exact ⟨memNat_cons_of_mem x t ts hr, hkn⟩

/-- L4 (allowlist soundness): every bound tool is both requested and known. -/
theorem l4_bound_subset_requested (known requested bound : List Nat)
    (hres : resolveAllowlist known requested = some bound) (x : Nat)
    (hb : memNat x bound = true) :
    memNat x requested = true ∧ memNat x known = true :=
  resolveAllowlistAux_bound_in_requested_and_known known requested [] bound x hres hb

/-- L4 (confinement): a tool not in `requested` is never bound. -/
theorem l4_disallowed_tool_never_bound (known requested bound : List Nat)
    (hres : resolveAllowlist known requested = some bound) (x : Nat)
    (hnot : memNat x requested = false) :
    memNat x bound = false := by
  cases hb : memNat x bound with
  | false => rfl
  | true =>
    have ⟨hr, _⟩ := l4_bound_subset_requested known requested bound hres x hb
    rw [hnot] at hr
    cases hr

end ARP.Integrity
