"""Component-parameter dependency graph, min-cut partitioning, DAG waves, and conflict subgraphs."""

from __future__ import annotations

import math
from collections import deque

from datum_cad.schemas import AssemblySnapshot, MatingConstraint

from datum_swarm.models import EditDirective, PartitionPlan

_CONSTRAINT_WEIGHTS: dict[str, float] = {
    "bolt_pattern_match": 2.0,
    "shaft_bore_clearance": 2.5,
    "flange_flush": 2.0,
    "envelope_fit": 1.5,
    "thermal_clearance": 1.0,
    "non_interference": 1.0,
}


class DependencyGraph:
    """Component-parameter coupling graph G = (V, E) built from assembly constraints."""

    def __init__(self, snapshot: AssemblySnapshot) -> None:
        self.snapshot = snapshot
        self.nodes: list[str] = [c.id for c in snapshot.components]
        self.node_set: set[str] = set(self.nodes)
        self.constraints: list[MatingConstraint] = list(snapshot.constraints)

        self.adj: dict[str, dict[str, list[MatingConstraint]]] = {n: {} for n in self.nodes}
        self.weights: dict[str, dict[str, float]] = {n: {} for n in self.nodes}
        self.edges: set[tuple[str, str]] = set()

        for c in self.constraints:
            u, v = c.component_a, c.component_b
            if u == v or u not in self.node_set or v not in self.node_set:
                continue
            key = (u, v) if u < v else (v, u)
            self.edges.add(key)
            w = _CONSTRAINT_WEIGHTS.get(c.kind, 1.0)
            self.adj[u].setdefault(v, []).append(c)
            self.adj[v].setdefault(u, []).append(c)
            self.weights[u][v] = self.weights[u].get(v, 0.0) + w
            self.weights[v][u] = self.weights[v].get(u, 0.0) + w

    def degree(self, node: str) -> int:
        return len(self.adj.get(node, {}))

    def weighted_degree(self, node: str) -> float:
        return sum(self.weights.get(node, {}).values())

    def coupling_density(self) -> float:
        n = len(self.nodes)
        if n < 2:
            return 0.0
        return round(2.0 * len(self.edges) / (n * (n - 1)), 4)

    def active_coupling_density(self, active_components: set[str]) -> float:
        active = active_components & self.node_set
        n = len(active)
        if n < 2:
            return 0.0
        active_edges = sum(1 for u, v in self.edges if u in active and v in active)
        return round(2.0 * active_edges / (n * (n - 1)), 4)

    def connected_components(self) -> list[list[str]]:
        visited: set[str] = set()
        comps: list[list[str]] = []
        for start in self.nodes:
            if start in visited:
                continue
            comp: list[str] = []
            q: deque[str] = deque([start])
            visited.add(start)
            while q:
                cur = q.popleft()
                comp.append(cur)
                for nxt in sorted(self.adj[cur]):
                    if nxt not in visited:
                        visited.add(nxt)
                        q.append(nxt)
            comp.sort()
            comps.append(comp)
        comps.sort(key=lambda c: (-len(c), c[0]))
        return comps

    def cut_weight(self, owner: dict[str, str]) -> float:
        total = 0.0
        for u, v in self.edges:
            if owner.get(u) != owner.get(v):
                total += self.weights[u][v]
        return total

    def topological_waves(self, directives: list[EditDirective] | None = None) -> list[list[str]]:
        """Compute deterministic acyclic wave layering for DAG scheduling and optimal sequential order."""
        directives = directives or []
        constraint_params: set[str] = {
            qp for c in self.constraints for qp in c.params_involved if "." in qp
        }
        coupled_prio: dict[str, int] = {}
        overall_prio: dict[str, int] = {}
        for d in directives:
            if d.unauthorized_attempt:
                continue
            overall_prio[d.component] = min(overall_prio.get(d.component, 999), d.priority)
            if d.qualified_name in constraint_params:
                coupled_prio[d.component] = min(coupled_prio.get(d.component, 999), d.priority)

        # Build a guaranteed-acyclic orientation over every undirected constraint edge.
        # Anchor components with primary (priority=1) coupled-interface directives precede
        # secondary (priority=2) or undirected neighbors.
        def node_rank(n: str) -> tuple[int, int, int, str]:
            # Smaller tuple => earlier in DAG
            return (
                coupled_prio.get(n, 999),
                overall_prio.get(n, 999),
                -self.degree(n),
                n,
            )

        dag_out: dict[str, set[str]] = {n: set() for n in self.nodes}
        indeg: dict[str, int] = {n: 0 for n in self.nodes}

        for u, v in sorted(self.edges):
            src, dst = (u, v) if node_rank(u) < node_rank(v) else (v, u)
            if dst not in dag_out[src]:
                dag_out[src].add(dst)
                indeg[dst] += 1

        waves: list[list[str]] = []
        remaining = set(self.nodes)
        while remaining:
            ready = sorted([n for n in remaining if indeg[n] == 0])
            if not ready:
                # Defensive fallback (impossible under strict total-order orientation)
                ready = [min(remaining, key=node_rank)]
            waves.append(ready)
            for u in ready:
                remaining.remove(u)
                for v in dag_out[u]:
                    indeg[v] -= 1
        return waves

    def partition_min_cut(
        self,
        num_workers: int,
        directives: list[EditDirective] | None = None,
    ) -> PartitionPlan:
        """Partition components across up to num_workers minimizing weighted cut edges while balancing load."""
        directives = directives or []
        k = max(1, min(num_workers, len(self.nodes)))
        worker_ids = [f"worker_{i}" for i in range(k)]
        capacity = math.ceil(len(self.nodes) / k)

        assignments: dict[str, list[str]] = {wid: [] for wid in worker_ids}
        owner: dict[str, str] = {}

        if k == 1:
            assignments[worker_ids[0]] = list(self.nodes)
            owner = {n: worker_ids[0] for n in self.nodes}
        else:
            # 1) Connected components: keep intact clusters together when they fit within capacity,
            # otherwise grow balanced affinity clusters via greedy max-internal-edge selection.
            unassigned = set(self.nodes)
            ccs = self.connected_components()

            # First place intact clusters that fit comfortably in a single worker slot
            for cc in ccs:
                if len(cc) <= capacity:
                    target_w = min(
                        worker_ids,
                        key=lambda w: (len(assignments[w]) + len(cc) > capacity, len(assignments[w]), w),
                    )
                    if len(assignments[target_w]) + len(cc) <= capacity:
                        for n in cc:
                            assignments[target_w].append(n)
                            owner[n] = target_w
                            unassigned.remove(n)

            # Next, greedily grow balanced partitions for remaining nodes maximizing internal edge affinity
            while unassigned:
                # Pick least-loaded worker that still has space
                wid = min(worker_ids, key=lambda w: (len(assignments[w]), w))
                if not assignments[wid]:
                    # Seed with highest-degree unassigned node
                    seed = max(sorted(unassigned), key=lambda n: (self.weighted_degree(n), n))
                else:
                    # Pick unassigned node with maximum edge weight into wid's existing components
                    owned_set = set(assignments[wid])
                    seed = max(
                        sorted(unassigned),
                        key=lambda n: (
                            sum(self.weights[n].get(m, 0.0) for m in owned_set),
                            -self.weighted_degree(n),
                            n,
                        ),
                    )
                assignments[wid].append(seed)
                owner[seed] = wid
                unassigned.remove(seed)

            # 2) Kernighan-Lin style local swap refinement to strictly minimize weighted cut edges
            improved = True
            max_passes = 25
            passes = 0
            while improved and passes < max_passes:
                improved = False
                passes += 1
                best_gain = 1e-9
                best_swap: tuple[str, str] | None = None
                node_list = self.nodes
                for i in range(len(node_list)):
                    u = node_list[i]
                    wu = owner[u]
                    for j in range(i + 1, len(node_list)):
                        v = node_list[j]
                        wv = owner[v]
                        if wu == wv:
                            continue
                        # Gain of swapping u <-> v
                        ext_u_to_v = sum(self.weights[u].get(x, 0.0) for x in assignments[wv] if x != v)
                        int_u = sum(self.weights[u].get(x, 0.0) for x in assignments[wu] if x != u)
                        ext_v_to_u = sum(self.weights[v].get(x, 0.0) for x in assignments[wu] if x != u)
                        int_v = sum(self.weights[v].get(x, 0.0) for x in assignments[wv] if x != v)
                        gain = (ext_u_to_v - int_u) + (ext_v_to_u - int_v)
                        if gain > best_gain:
                            best_gain = gain
                            best_swap = (u, v)
                if best_swap is not None:
                    u, v = best_swap
                    wu, wv = owner[u], owner[v]
                    assignments[wu].remove(u)
                    assignments[wv].remove(v)
                    assignments[wu].append(v)
                    assignments[wv].append(u)
                    owner[u], owner[v] = wv, wu
                    improved = True

        # Canonical sort within each worker
        for comps in assignments.values():
            comps.sort()

        cut_edges: list[str] = []
        internal_edges: list[str] = []
        for c in self.constraints:
            if c.component_a not in owner or c.component_b not in owner:
                continue
            if owner[c.component_a] != owner[c.component_b]:
                cut_edges.append(c.id)
            else:
                internal_edges.append(c.id)

        active_comps = {d.component for d in directives if not d.unauthorized_attempt}
        return PartitionPlan(
            num_workers=k,
            worker_assignments=assignments,
            component_owner=owner,
            cut_edges=cut_edges,
            internal_edges=internal_edges,
            coupling_density=self.coupling_density(),
            active_coupling_density=self.active_coupling_density(active_comps),
            connected_components=self.connected_components(),
            dag_waves=self.topological_waves(directives),
        )

    def partition_round_robin(
        self,
        num_workers: int,
        directives: list[EditDirective] | None = None,
    ) -> PartitionPlan:
        """Dependency-blind round-robin partitioning (used by naive_parallel baseline)."""
        directives = directives or []
        k = max(1, min(num_workers, len(self.nodes)))
        worker_ids = [f"worker_{i}" for i in range(k)]
        assignments: dict[str, list[str]] = {wid: [] for wid in worker_ids}
        owner: dict[str, str] = {}
        for idx, cid in enumerate(self.nodes):
            wid = worker_ids[idx % k]
            assignments[wid].append(cid)
            owner[cid] = wid

        cut_edges = [
            c.id
            for c in self.constraints
            if c.component_a in owner and c.component_b in owner and owner[c.component_a] != owner[c.component_b]
        ]
        internal_edges = [
            c.id
            for c in self.constraints
            if c.component_a in owner and c.component_b in owner and owner[c.component_a] == owner[c.component_b]
        ]
        active_comps = {d.component for d in directives if not d.unauthorized_attempt}
        return PartitionPlan(
            num_workers=k,
            worker_assignments=assignments,
            component_owner=owner,
            cut_edges=cut_edges,
            internal_edges=internal_edges,
            coupling_density=self.coupling_density(),
            active_coupling_density=self.active_coupling_density(active_comps),
            connected_components=self.connected_components(),
            dag_waves=self.topological_waves(directives),
        )

    def minimal_conflict_subgraph(
        self,
        conflicting_components: set[str],
        violated_constraint_ids: set[str] | None = None,
        include_equality_chain: bool = True,
    ) -> list[str]:
        """Extract ONLY the minimal subgraph S subset G required to repair detected conflicts.

        For pure geometric collisions, S contains only the colliding components.
        For violated equality constraints (e.g. bolt_pattern_match), S expands ONLY along
        equality edges of the same violated parameter if a change could cascade, leaving all
        unrelated components completely preserved!
        """
        violated_constraint_ids = violated_constraint_ids or set()
        subgraph: set[str] = set(conflicting_components & self.node_set)

        if not include_equality_chain or not violated_constraint_ids:
            return sorted(subgraph)

        # Find parameter suffixes & exact seed nodes involved in violated equality constraints
        violated_eq_params: set[str] = set()
        eq_seed_nodes: set[str] = set()
        for c in self.constraints:
            if c.id in violated_constraint_ids and c.kind in ("bolt_pattern_match", "flange_flush"):
                subgraph.add(c.component_a)
                subgraph.add(c.component_b)
                eq_seed_nodes.add(c.component_a)
                eq_seed_nodes.add(c.component_b)
                for p in c.params_involved:
                    if "." in p:
                        violated_eq_params.add(p.split(".", 1)[1])

        if not violated_eq_params or not eq_seed_nodes:
            return sorted(subgraph)

        # Expand strictly from violated equality seed nodes along matching equality constraints
        # on the SAME parameter suffix, NEVER bleeding from unrelated spatial-conflict nodes!
        queue = deque(sorted(eq_seed_nodes))
        visited_eq = set(eq_seed_nodes)
        while queue:
            cur = queue.popleft()
            for nbr, clist in self.adj.get(cur, {}).items():
                if nbr in visited_eq:
                    continue
                for c in clist:
                    if c.kind in ("bolt_pattern_match", "flange_flush"):
                        suffixes = {p.split(".", 1)[1] for p in c.params_involved if "." in p}
                        if suffixes & violated_eq_params:
                            visited_eq.add(nbr)
                            subgraph.add(nbr)
                            queue.append(nbr)
                            break

        return sorted(subgraph)
