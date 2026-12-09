#!/bin/sh
# usage: run.sh <tree: audit|base> <probe file> [pytest args]
S=<audit-evidence>/security
TREE=<audit-tree>
[ "$1" = base ] && TREE=<base-tree>
shift
F=$1; shift
cd $TREE/backend && PYTHONDONTWRITEBYTECODE=1 PYTHONPYCACHEPREFIX=$S/pycache PYTHONPATH=. ../.venv/bin/python -m pytest \
  -p no:cacheprovider -o addopts="" --rootdir=$S/probes --basetemp=$S/tmp/$(basename $F .py)-$(basename $TREE) \
  -q -s "$@" $S/probes/$F
