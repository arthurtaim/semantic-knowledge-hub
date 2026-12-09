import sys
sys.path.insert(0, ".")
from tests import test_pre02_round5_grammar_secrets as t
for shape in sorted(t.GRAMMAR_SHAPES):
    name, large = t.GRAMMAR_SHAPES[shape]
    if name != "NEGATION_RE":
        continue
    _n, small = t._grammar_shapes(t.AT_THE_LIMIT // t.GROWTH_FACTOR)[shape]
    vals = [t._growth("from app.services.relationship_discovery import extract", small, large, f"list(extract.{name}.finditer(text))") for _ in range(3)]
    print(f"{shape}: high CPU s = {[round(h,3) for _l,h in vals]}  ratio = {[round(h/max(l,1e-4),1) for l,h in vals]}  limit {t.LIMIT}")
