"""Summarise run_p3/p3_e2e.json (written by p3_e2e.py). Run: python p3_summarize.py <run_p3 dir>"""
import json, sys
d = json.load(open(sys.argv[1] + "/p3_e2e.json"))
for k in ("R1_scope_inversion", "R1b_not_using"):
    print("=====", k, d[k]["question"])
    for mode in ("m14_on", "m14_off"):
        b = d[k][mode]; print(" ", mode, "frame", b["frame"]); print("    cited docs", sorted({c[0] for c in b["citations"]}), "unfocused", b["unfocused"])
r = d["R2_temporal"]; b = r["m14_on"]
print("\n===== R2_temporal", r["question"], "frame", b["frame"])
for c in b["claims"]: print("  ", {k: c[k] for k in ("claim_id", "value", "kind", "support", "modality", "scope_relation", "document_id")})
for k in b["conflicts"]: print("  CONFLICT", k[0], k[1])
r = d["R3_unchecked_narrative"]
print("\n===== R3 narrative:", r["answer_head"].split("\n")[0]); print("  citation [1]:", r["citations"][0]); print("  warnings:", r["warnings"])
r = d["R4_direction"]
print("\n===== R4", r["q_in"], "vs", r["q_out"], "same_links", r["same_links"], "same_flows", r["same_flows"]); print("  flows:", r["out"]["flows"])
print("  claims of the OUT question:", [(c["subject"], c["predicate"], c["object"], c["support"]) for c in r["out"]["claims"]])
r = d["R5_model_frame"]
print("\n===== R5 frames:", r["frames_reported"]); print("  same links/flows/claims:", r["same_links"], r["same_flows"], r["same_claims"])
print("  plan request carried profile_notes:", bool(d["R5_plan_requests"][0]["profile_notes"]))
print("\n===== R6 C vs B:", d["R6_C_vs_B"])
p = d["R6_profile_derived:domain:process-metadata"]
print("  domain process-metadata state", p["state"], "gaps", p["gaps"])
for c in p["claims"]:
    if c["aspect"] in ("purpose", "contrast"):
        print("   ", c["claim_id"], c["aspect"], c["modality"], (c.get("source") or {}).get("document_id"), "::", c["text"][:90])
print("\n===== R7 mentions:", d["R7_mentions"])
