"""run_with_env.py TREE(audit|base) STATE_NAME EXTRA_JSON -- cmd...: runs cmd with the allowlisted env, cwd=scratch."""
import json, os, subprocess, sys
sys.path.insert(0, os.path.dirname(__file__))
from common import S, TREES, app_env, fresh_state, stress_corpus
tree = TREES[sys.argv[1]]
state = fresh_state(sys.argv[2])
extra = json.loads(sys.argv[3])
cmd = sys.argv[sys.argv.index("--") + 1:]
corpus = stress_corpus(S / "corpus" / "knowledge")
env = app_env(tree, state, corpus, extra=extra)
sys.exit(subprocess.call(cmd, env=env, cwd=str(S / "state")))
