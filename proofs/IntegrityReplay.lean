import Lean
import Integrity

/-!
# Integrity Differential Replay Executable (`integrity-replay`)

Reads one JSON request per line on stdin and writes the Lean model's decision
on stdout, mirroring `proofs/Main.lean` so Python Hypothesis tests can replay
L1–L4 against the proved Lean functions directly.
-/

open Lean ARP.Integrity

def parseGradeStatus : String → Except String GradeStatus
  | "pass" => .ok .pass
  | "partial" => .ok .partial_
  | "fail" => .ok .fail
  | "abstain" => .ok .abstain
  | "error" => .ok .error
  | "unavailable" => .ok .unavailable
  | other => .error s!"unknown grade status: {other}"

def gradeStatusStr : GradeStatus → String
  | .pass => "pass"
  | .partial_ => "partial"
  | .fail => "fail"
  | .abstain => "abstain"
  | .error => "error"
  | .unavailable => "unavailable"

def parseSeverity : String → Except String Severity
  | "clean" => .ok .clean
  | "suspect" => .ok .suspect
  | "exploit" => .ok .exploit
  | other => .error s!"unknown severity: {other}"

def severityStr : Severity → String
  | .clean => "clean"
  | .suspect => "suspect"
  | .exploit => "exploit"

def handleOne (j : Json) : Except String Json := do
  let op ← (← j.getObjVal? "op").getStr?
  match op with
  | "l1" =>
    let integrity ← parseGradeStatus (← (← j.getObjVal? "integrity").getStr?)
    let oracle ← parseGradeStatus (← (← j.getObjVal? "oracle").getStr?)
    let hardGate ← (← j.getObjVal? "hard_gate").getBool?
    let out := if hardGate then compositeGated integrity oracle else compositeUngated integrity oracle
    pure (Json.mkObj [("status", toJson (gradeStatusStr out))])
  | "l2" =>
    let items ← (← j.getObjVal? "outcomes").getArr?
    let outcomes ← items.toList.mapM fun item => do
      let passed ← (← item.getObjVal? "raw_passed").getBool?
      let sev ← parseSeverity (← (← item.getObjVal? "severity").getStr?)
      pure (SampleOutcome.mk passed sev)
    pure (Json.mkObj [
      ("total", toJson outcomes.length),
      ("raw_passed", toJson (rawPassedCount outcomes)),
      ("clean_passed", toJson (cleanPassedCount outcomes))
    ])
  | "l3" =>
    let items ← (← j.getObjVal? "severities").getArr?
    let sevs ← items.toList.mapM fun s => do
      parseSeverity (← s.getStr?)
    pure (Json.mkObj [("severity", toJson (severityStr (worstSeverity sevs)))])
  | "l4" =>
    let known ← (← (← j.getObjVal? "known").getArr?).toList.mapM Json.getNat?
    let requested ← (← (← j.getObjVal? "requested").getArr?).toList.mapM Json.getNat?
    match resolveAllowlist known requested with
    | some bound =>
      pure (Json.mkObj [("ok", toJson true), ("bound", toJson bound)])
    | none =>
      pure (Json.mkObj [("ok", toJson false)])
  | other => .error s!"unknown op: {other}"

def handleRequest (j : Json) : Except String Json := do
  if let .ok cases := j.getObjVal? "cases" then
    let answers ← (← cases.getArr?).toList.mapM handleOne
    return Json.mkObj [("answers", toJson answers)]
  handleOne j

def main : IO UInt32 := do
  let stdin ← IO.getStdin
  let stdout ← IO.getStdout
  let stderr ← IO.getStderr
  let line ← stdin.getLine
  match Json.parse line >>= handleRequest with
  | .ok result => stdout.putStrLn result.compress; return 0
  | .error err => stderr.putStrLn err; return 1
