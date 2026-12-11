"""M14.E1 Semantic Profiles — the derived passport of a system or an experimental domain (docs/m14/09 §3.2).

A profile is DERIVED knowledge: never a verified citation, never a source for another profile, never written into the
knowledge base. Every claim keeps where it came from: a verbatim span of an approved document (`quote`), a typed edge
people declared (`edge`, by its id) or document metadata (`metadata`); a gap has no source (missing knowledge is not a
negative fact)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ProfileKind = Literal["system", "domain"]
ProfileState = Literal["usable", "incomplete", "stale", "failed"]
ProfileModality = Literal["asserted", "conditional", "negated", "hypothesis", "historical", "unknown"]


class ProfileSourceInfo(BaseModel):
    kind: Literal["quote", "edge", "metadata"]
    document_id: str | None = None
    revision: str | None = None
    section: str | None = None
    edge_id: str | None = None
    declared_in: list[str] = Field(default_factory=list)
    # M14.1 SM-01: the analyst's «Актуальность» of the source when it limits the claim (outdated / needs_clarification)
    actuality: str | None = None


class ProfileClaimInfo(BaseModel):
    claim_id: str
    # purpose | boundary | characteristic_entities | constraint | typical_relation | alias_signal | tag_signal |
    # contrast | gap
    aspect: str
    text: str = Field(max_length=600)
    modality: ProfileModality
    source: ProfileSourceInfo | None = None
    experimental: bool = False  # tags and aliases: a signal, never membership
    # M14.1 SM-03 (`llm/1`): a model-written claim — every quote it stands on (`source` is the first); never evidence
    generated: bool = False
    evidence: list[ProfileSourceInfo] = Field(default_factory=list)


class ProfileManifestEntry(BaseModel):
    document_id: str
    revision: str
    status: str | None = None  # M14.1 SM-06: the document's publication status as the profile read it
    # M14.1 SM-01: the analyst's «Актуальность» of the document as the profile read it (None: never assessed); a new
    # assessment or comment is a new version, so a profile built before it is never served as current
    actuality: str | None = None
    assessed_revision: str | None = None
    actuality_version: int | None = None


class ProfileInfo(BaseModel):
    profile_id: str  # derived:system:<key> | derived:domain:<scope>
    kind: ProfileKind
    subject_ref: str  # ent:system:<key> (an M9 entity) | exp:domain:<scope> (an experimental scoped id)
    label: str
    state: ProfileState
    algorithm: str
    schema_version: int = 1
    artifact_revision: str
    experimental: bool = False
    # M14.1 SM-02: a domain profile is an aggregate of the documents people put into the scope, not a description
    aggregate: bool = False
    derived: Literal[True] = True
    claims: list[ProfileClaimInfo] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    # every document READ to build it (cited or not), as this reader sees it — never a document they cannot see
    manifest: list[ProfileManifestEntry] = Field(default_factory=list)
    # M14.1 SM-06: the entity ontology version and the document statuses the build admitted ([]: all
    # the reader sees) — inputs the reader may know; internal fingerprints are never exposed
    projection: str | None = None
    statuses: list[str] = Field(default_factory=list)
    # M14.1 SM-03: `llm/1` only — the provider and prompt version that wrote the claims, and how many of the model's
    # claims the server dropped (an unknown quote, aspect or modality, no quote)
    generator: str | None = None
    rejected_claims: int = 0


class ProfileListItem(BaseModel):
    profile_id: str
    kind: ProfileKind
    subject_ref: str
    label: str
    state: ProfileState
    experimental: bool
    derived: Literal[True] = True
