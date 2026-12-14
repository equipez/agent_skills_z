import Lean
import Lean.Util.CollectAxioms
import MyPaper

/- Run in the project's Lake environment. Use the defining module, not the namespace
   alone, to separate the paper from imported libraries. Never execute paper text. -/
open Lean Elab Command in
run_cmd do
  let env ← getEnv
  let mut modules : Array String := #[]
  let mut names : NameSet := {}
  let mut rows : Array Json := #[]
  for m in env.header.moduleNames, md in env.header.moduleData do
    unless (`MyPaper).isPrefixOf m do continue
    modules := modules.push m.toString
    for name in md.constNames do
      names := names.insert name
  for m in env.header.moduleNames, md in env.header.moduleData do
    unless (`MyPaper).isPrefixOf m do continue
    for name in md.constNames do
      let some ci := env.find? name | throwError "Missing declaration {name}"
      let kind := match ci with
        | .thmInfo _ => if env.isProjectionFn name then "field" else "theorem"
        | .axiomInfo _ => "axiom"
        | .inductInfo _ => "inductive"
        | .defnInfo _ => "definition"
        | .opaqueInfo _ => "opaque"
        | _ => "generated"
      let loc ← findDeclarationRanges? name
      let line := (loc.map (·.selectionRange.pos.line)).getD 0
      let col := (loc.map (·.selectionRange.pos.column)).getD 0
      let refs : Array String := match ci.value? (allowOpaque := true) with
        | some v => (v.getUsedConstants.filter names.contains).map (fun (n : Name) => n.toString)
        | none => #[]
      let mut sig := ""
      let mut axs : Array String := #[]
      if kind == "theorem" && line != 0 then
        sig ← liftTermElabM do
          return (← Meta.ppExpr ci.type).pretty 120
      if line != 0 && kind != "generated" then
        axs := (← Lean.collectAxioms name).map (fun (n : Name) => n.toString)
      rows := rows.push <| Json.mkObj [
        ("module", toJson m.toString), ("name", toJson name.toString),
        ("kind", toJson kind), ("line", toJson line), ("column", toJson col),
        ("internal", toJson name.isInternal), ("private", toJson (isPrivateName name)),
        ("signature", toJson sig), ("axioms", toJson axs), ("refs", toJson refs),
        ("typeRefs", toJson ((ci.type.getUsedConstants.filter names.contains).map (fun (n : Name) => n.toString)))]
  let result := Json.mkObj [("modules", toJson modules), ("rows", toJson rows)]
  IO.println ("LEAN_FORMALIZE_JSON " ++ result.compress)
