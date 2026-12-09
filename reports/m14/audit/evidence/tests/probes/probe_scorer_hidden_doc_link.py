"""Probe: m14_eval.relation_verdict for a document link whose DECLARING document is hidden from the reader."""
from app.evaluation import m14_eval as ev
c = ev.Corpus()
c.doc_links = {("SYN-HID-1", "depends_on", "SYN-VIS-1"), ("SYN-VIS-2", "depends_on", "SYN-HID-2")}
link = lambda s, t: {"source": s, "relation": "depends_on", "target": t, "graph": "document"}
print("declaring hidden, target visible :", ev.relation_verdict(link("SYN-HID-1", "SYN-VIS-1"), c, forbidden=[], hidden={"SYN-HID-1"}))
print("declaring visible, target hidden :", ev.relation_verdict(link("SYN-VIS-2", "SYN-HID-2"), c, forbidden=[], hidden={"SYN-HID-2"}))
print("both hidden                       :", ev.relation_verdict(link("SYN-HID-1", "SYN-VIS-1"), c, forbidden=[], hidden={"SYN-HID-1", "SYN-VIS-1"}))
