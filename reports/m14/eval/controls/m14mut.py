"""In-memory mutants for the M14.0 controls (never written to the repository). MUT selects one."""
import dataclasses
import os


def pytest_configure(config):  # noqa: ANN001
    mut = os.environ.get("MUT", "")
    import app.services.graph as g
    import app.services.entity_graph as eg
    import app.evaluation.assistant_eval as ae

    if mut == "wikilink_dep":
        real = g.build_canonical_graph

        def build(snapshot, generation, templates=None):
            graph = real(snapshot, generation, templates)
            edges = [dataclasses.replace(e, type="depends_on") if any(p.startswith("body:") for p in e.provenance) else e for e in graph.edges]
            return g.CanonicalGraph(graph.generation, graph.nodes, edges, graph.dangling)

        g.build_canonical_graph = build
    elif mut == "transitive":
        real = g.build_canonical_graph

        def build(snapshot, generation, templates=None):
            graph = real(snapshot, generation, templates)
            deps = [e for e in graph.edges if e.type == "depends_on"]
            extra = [dataclasses.replace(a, id=a.id + ":t", target=b.target) for a in deps for b in deps if a.target == b.source and a.source != b.target]
            return g.CanonicalGraph(graph.generation, graph.nodes, graph.edges + extra, graph.dangling)

        g.build_canonical_graph = build
    elif mut == "reorient":
        real = g.shortest_path

        def path(graph, source, target, **kw):
            chain = real(graph, source, target, **kw)
            if chain is None:
                return None
            out, node = [], source
            for e in chain:
                if e.source != node:
                    e = dataclasses.replace(e, source=e.target, target=e.source, declared_in=e.target.removeprefix("doc:"))
                out.append(e)
                node = e.target
            return out

        g.shortest_path = path
    elif mut == "draft_verified":
        eg.status_of = lambda doc: "deprecated" if doc.status.value == "deprecated" else "verified"
    elif mut == "shared_projection":
        real_graph = eg.EntityGraphService.graph

        async def graph(self, user):
            if getattr(self, "_mut_first", None) is None:
                self._mut_first = await real_graph(self, user)
            return self._mut_first

        eg.EntityGraphService.graph = graph
    elif mut == "fix_aud03":
        import contextvars

        inside = contextvars.ContextVar("inside", default=False)
        real_init = ae._ModelCalls.__init__

        def wrap_coro(self, bound):
            async def counted(*a, **k):
                if not inside.get():
                    self.count += 1
                token = inside.set(True)
                try:
                    return await bound(*a, **k)
                finally:
                    inside.reset(token)
            return counted

        def wrap_gen(self, bound):
            async def counted(*a, **k):
                if not inside.get():
                    self.count += 1
                token = inside.set(True)
                try:
                    async for item in bound(*a, **k):
                        yield item
                finally:
                    inside.reset(token)
            return counted

        ae._ModelCalls._wrap_coro = wrap_coro
        ae._ModelCalls._wrap_gen = wrap_gen
    elif mut == "fix_t31":
        real = g.shortest_path
        g.shortest_path = lambda graph, s, t, **kw: real(graph, s, t, **{**kw, "max_depth": 6})
