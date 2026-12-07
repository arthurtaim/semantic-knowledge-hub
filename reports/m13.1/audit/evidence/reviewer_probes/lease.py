"""Audit: lease expiry while the owner still runs; stale owner bind/release; cross-actor; two store instances."""
import tempfile
from datetime import timedelta
from pathlib import Path
import app
from app.orchestration.keys import ProposalKeyStore, PENDING, lease_for
print("app from", app.__file__)
p = Path(tempfile.mkdtemp()) / "s.sqlite3"
a_store, b_store = ProposalKeyStore(p, lease=lease_for(45)), ProposalKeyStore(p, lease=lease_for(45))
print("lease:", a_store.lease)
print("A reserve:", a_store.reserve("alice", "K", "A"))
print("B reserve (live lease):", repr(b_store.reserve("alice", "K", "B")))
print("bob same key:", bob := b_store.reserve("bob", "K", "X"))
real = ProposalKeyStore._now
ProposalKeyStore._now = staticmethod(lambda: real() + timedelta(seconds=76))
print("B reserve after expiry (takeover):", b_store.reserve("alice", "K", "B"))
print("stale A bind:", a_store.bind("alice", "K", "AIP-A", "A"), "| stale A release:", a_store.release("alice", "K", "A"))
print("B bind:", b_store.bind("alice", "K", "AIP-B", "B"))
print("C reserve -> bound id:", c := a_store.reserve("alice", "K", "C"))
print("C replace stale id (CAS fails):", a_store.reserve("alice", "K", "C", replace="AIP-OTHER"))
print("C replace bound id:", a_store.reserve("alice", "K", "C", replace="AIP-B"))
ProposalKeyStore._now = real
a_store.close(); b_store.close()
