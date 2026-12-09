"""Required warnings are matched by keywords anywhere in the answer, including the quoted document text: the corpus
phrase «условного источника» (every DEMO-INT overview says «из условного источника ARIS») satisfies a required
«conditional» warning; «история изменений» satisfies «historical»."""
from mini import corpus, score, cite, show
from app.evaluation import m14_eval as ev
c = corpus()
case = {"id": "P15", "answerable": True, "hidden": [], "required": [], "warnings": ["conditional", "historical"]}
quote_only = {"answer": "[1] «Поток переносит метаданные из условного источника ARIS.» [2] «История изменений: v1.0.»",
              "citations": [], "workflow": {}}
r = score(case, quote_only, c)
show("warnings_met/required (no warning was given, only quotes)", f"{r.warnings_met}/{r.warnings_required}")
