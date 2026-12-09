"""P18 (T36): owner and reader-b alternate on ONE executor (shared projection caches); reader-b must never see the
hidden document's declarations, the owner must see them."""
from probe_lib import Harness, SCR, show
from app.domain.models import UserContext
import p12_acl_differential  # builds p12-full
R = UserContext(user_id="reader-b", display_name="Reader B"); O = UserContext(user_id="owner", display_name="Owner")
h = Harness(SCR / "kb" / "p12-full", m14=True, hidden={"reader-b": frozenset({"AUD-HID-001"})})
call = {"operation": "resolve", "graph": "entity", "label": "Ядро"}
ev = {"operation": "evidence_lookup", "graph": "entity", "item_id": "rel:ent:integration:INT-1>reads_from>ent:system:SYS-CORE"}
for who in (O, R, O, R):
    a = h.call(call, reader=who); b = h.call(ev, reader=who)
    print(who.user_id, a.payload["status"], [c["entity_id"] for c in a.payload["candidates"]], [e["document_id"] for e in b.payload["evidence"]])
