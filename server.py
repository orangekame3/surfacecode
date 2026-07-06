from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import asdict, dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

try:
    import stim  # type: ignore
except Exception:  # pragma: no cover - optional runtime dependency
    stim = None


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "web"


@dataclass(frozen=True)
class Qubit:
    id: str
    index: int
    kind: str
    x: float
    y: float
    role: str


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    kind: str
    layer: int | None = None


@dataclass(frozen=True)
class Stabilizer:
    id: str
    kind: str
    ancilla: str
    data: list[str]
    x: float
    y: float


def clamp_int(value: str | None, default: int, low: int, high: int) -> int:
    if value is None:
        return default
    try:
        return max(low, min(high, int(value)))
    except ValueError:
        return default


def clamp_float(value: str | None, default: float, low: float, high: float) -> float:
    if value is None:
        return default
    try:
        return max(low, min(high, float(value)))
    except ValueError:
        return default


def data_id(x: int, y: int, patch: str = "") -> str:
    return f"{patch}d{x}_{y}" if patch else f"d{x}_{y}"


def ancilla_id(kind: str, x: int, y: int | str, patch: str = "") -> str:
    prefix = f"{patch}{kind.lower()}" if patch else kind.lower()
    return f"{prefix}{x}_{y}"


def append_stabilizer(
    qubits: list[Qubit],
    edges: list[Edge],
    stabilizers: list[Stabilizer],
    *,
    index: int,
    sid: str,
    aid: str,
    kind: str,
    x: float,
    y: float,
    role: str,
    members: list[str],
    edge_kind: str = "stabilizer",
) -> int:
    qubits.append(Qubit(aid, index, "ancilla", x, y, role))
    stabilizers.append(Stabilizer(sid, kind, aid, members, x, y))
    for layer, did in enumerate(members):
        edges.append(Edge(aid, did, edge_kind, layer))
    return index + 1


def assign_coupling_layers(edges: list[Edge], layers: int = 4) -> None:
    coupling_indices = [index for index, edge in enumerate(edges) if edge.kind in {"stabilizer", "merge"}]
    used: dict[str, set[int]] = {}
    assigned: dict[int, int] = {}

    def available(edge_index: int) -> set[int]:
        edge = edges[coupling_indices[edge_index]]
        source_used = used.get(edge.source, set())
        target_used = used.get(edge.target, set())
        return set(range(layers)) - source_used - target_used

    def choose_edge() -> int | None:
        best_index = None
        best_key = None
        for edge_index, source_index in enumerate(coupling_indices):
            edge = edges[source_index]
            if edge_index in assigned:
                continue
            choices = available(edge_index)
            degree = len(used.get(edge.source, set())) + len(used.get(edge.target, set()))
            key = (len(choices), -degree, edge.source, edge.target)
            if best_key is None or key < best_key:
                best_key = key
                best_index = edge_index
        return best_index

    def search() -> bool:
        edge_index = choose_edge()
        if edge_index is None:
            return True
        choices = sorted(available(edge_index))
        edge = edges[coupling_indices[edge_index]]
        for layer in choices:
            assigned[edge_index] = layer
            used.setdefault(edge.source, set()).add(layer)
            used.setdefault(edge.target, set()).add(layer)
            if search():
                return True
            used[edge.source].remove(layer)
            used[edge.target].remove(layer)
            del assigned[edge_index]
        return False

    if not search():
        raise ValueError("Could not schedule stabilizer couplings without layer conflicts")
    for edge_index, layer in assigned.items():
        source_index = coupling_indices[edge_index]
        edge = edges[source_index]
        edges[source_index] = Edge(edge.source, edge.target, edge.kind, layer)


def add_rotated_patch(
    qubits: list[Qubit],
    edges: list[Edge],
    stabilizers: list[Stabilizer],
    *,
    distance: int,
    patch: str,
    x_offset: float,
    label: str,
    start_index: int,
) -> int:
    index = start_index
    for y in range(distance):
        for x in range(distance):
            qubits.append(
                Qubit(
                    data_id(x, y, patch),
                    index,
                    "data",
                    x_offset + x * 2.0,
                    y * 2.0,
                    label,
                )
            )
            index += 1

    for y in range(distance - 1):
        for x in range(distance - 1):
            kind = "X" if (x + y) % 2 == 0 else "Z"
            members = [
                data_id(x, y, patch),
                data_id(x + 1, y, patch),
                data_id(x, y + 1, patch),
                data_id(x + 1, y + 1, patch),
            ]
            index = append_stabilizer(
                qubits,
                edges,
                stabilizers,
                index=index,
                sid=f"{patch.upper()}{kind}B{x}_{y}",
                aid=ancilla_id(kind, x, y, patch),
                kind=kind,
                x=x_offset + x * 2.0 + 1.0,
                y=y * 2.0 + 1.0,
                role=f"{kind} bulk stabilizer {label}",
                members=members,
            )

    for x in range(0, distance - 1, 2):
        for side, y, ay in [("top", 0, -1.0), ("bottom", distance - 1, (distance - 1) * 2.0 + 1.0)]:
            index = append_stabilizer(
                qubits,
                edges,
                stabilizers,
                index=index,
                sid=f"{patch.upper()}Z{side[0].upper()}{x}",
                aid=ancilla_id("Z", x, side, patch),
                kind="Z",
                x=x_offset + x * 2.0 + 1.0,
                y=ay,
                role=f"Z {side} smooth-boundary stabilizer {label}",
                members=[data_id(x, y, patch), data_id(x + 1, y, patch)],
            )

    for y in range(0, distance - 1, 2):
        for side, x, ax in [("left", 0, x_offset - 1.0), ("right", distance - 1, x_offset + (distance - 1) * 2.0 + 1.0)]:
            index = append_stabilizer(
                qubits,
                edges,
                stabilizers,
                index=index,
                sid=f"{patch.upper()}X{side[0].upper()}{y}",
                aid=ancilla_id("X", y, side, patch),
                kind="X",
                x=ax,
                y=y * 2.0 + 1.0,
                role=f"X {side} rough-boundary stabilizer {label}",
                members=[data_id(x, y, patch), data_id(x, y + 1, patch)],
            )

    for y in range(distance - 1):
        for x in range(distance - 1):
            edges.append(Edge(data_id(x, y, patch), data_id(x + 1, y + 1, patch), "next-nearest", None))
            edges.append(Edge(data_id(x + 1, y, patch), data_id(x, y + 1, patch), "next-nearest", None))

    mid = distance // 2
    for x in range(distance - 1):
        edges.append(Edge(data_id(x, mid, patch), data_id(x + 1, mid, patch), "logical-x", None))
    for y in range(distance - 1):
        edges.append(Edge(data_id(mid, y, patch), data_id(mid, y + 1, patch), "logical-z", None))

    return index


def build_memory_layout(distance: int) -> tuple[list[Qubit], list[Edge], list[Stabilizer], list[dict[str, Any]]]:
    qubits: list[Qubit] = []
    edges: list[Edge] = []
    stabilizers: list[Stabilizer] = []
    index = 0
    for y in range(3):
        for x in range(3):
            qubits.append(Qubit(data_id(x, y), index, "data", x * 2.0, y * 2.0, "logical memory data"))
            index += 1

    checks = [
        ("X0", "X", 1.0, 1.0, [data_id(0, 0), data_id(1, 0), data_id(0, 1), data_id(1, 1)], "X bulk stabilizer"),
        ("Z0", "Z", 3.0, 1.0, [data_id(1, 0), data_id(2, 0), data_id(1, 1), data_id(2, 1)], "Z bulk stabilizer"),
        ("Z1", "Z", 1.0, 3.0, [data_id(0, 1), data_id(1, 1), data_id(0, 2), data_id(1, 2)], "Z bulk stabilizer"),
        ("X1", "X", 3.0, 3.0, [data_id(1, 1), data_id(2, 1), data_id(1, 2), data_id(2, 2)], "X bulk stabilizer"),
        ("Z2", "Z", 1.0, -1.0, [data_id(0, 0), data_id(1, 0)], "Z top smooth-boundary stabilizer"),
        ("Z3", "Z", 3.0, 5.0, [data_id(1, 2), data_id(2, 2)], "Z bottom smooth-boundary stabilizer"),
        ("X2", "X", -1.0, 3.0, [data_id(0, 1), data_id(0, 2)], "X left rough-boundary stabilizer"),
        ("X3", "X", 5.0, 1.0, [data_id(2, 0), data_id(2, 1)], "X right rough-boundary stabilizer"),
    ]
    for sid, kind, x, y, members, role in checks:
        index = append_stabilizer(
            qubits,
            edges,
            stabilizers,
            index=index,
            sid=sid,
            aid=sid.lower(),
            kind=kind,
            x=x,
            y=y,
            role=role,
            members=members,
        )

    for y in range(2):
        for x in range(2):
            edges.append(Edge(data_id(x, y), data_id(x + 1, y + 1), "next-nearest", None))
            edges.append(Edge(data_id(x + 1, y), data_id(x, y + 1), "next-nearest", None))
    for x in range(2):
        edges.append(Edge(data_id(x, 2), data_id(x + 1, 2), "logical-x", None))
    for y in range(2):
        edges.append(Edge(data_id(0, y), data_id(0, y + 1), "logical-z", None))

    assign_coupling_layers(edges)
    return qubits, edges, stabilizers, [{"label": "Distance-3 rotated logical memory", "x": 0.0, "y": -2.0}]


def build_surgery_layout(distance: int) -> tuple[list[Qubit], list[Edge], list[Stabilizer], list[dict[str, Any]]]:
    qubits: list[Qubit] = []
    edges: list[Edge] = []
    stabilizers: list[Stabilizer] = []
    # Paper-inspired distance-3 lattice surgery preset:
    # two 3x3 logical patches plus three bridge data qubits form a 7x3
    # elongated rotated surface code during merge.
    width = 7
    height = 3
    index = 0
    col_to_id: dict[tuple[int, int], str] = {}

    for row in range(height):
        for col in range(width):
            if col < 3:
                qid = data_id(col, row, "l")
                role = "logical A data"
            elif col == 3:
                qid = data_id(0, row, "b")
                role = "merge ancilla data"
            else:
                qid = data_id(col - 4, row, "r")
                role = "logical B data"
            col_to_id[(col, row)] = qid
            qubits.append(Qubit(qid, index, "data", col * 2.0, row * 2.0, role))
            index += 1

    for row in range(height - 1):
        for col in range(width - 1):
            crosses_bridge = col in {2, 3}
            kind = "X" if crosses_bridge else ("X" if (col + row) % 2 == 0 else "Z")
            edge_kind = "merge" if crosses_bridge and kind == "X" else "stabilizer"
            role = (
                f"{kind} merge-boundary stabilizer"
                if edge_kind == "merge"
                else f"{kind} bulk stabilizer in elongated code"
            )
            members = [
                col_to_id[(col, row)],
                col_to_id[(col + 1, row)],
                col_to_id[(col, row + 1)],
                col_to_id[(col + 1, row + 1)],
            ]
            index = append_stabilizer(
                qubits,
                edges,
                stabilizers,
                index=index,
                sid=f"L3{kind}B{col}_{row}",
                aid=f"l3{kind.lower()}{col}_{row}",
                kind=kind,
                x=col * 2.0 + 1.0,
                y=row * 2.0 + 1.0,
                role=role,
                members=members,
                edge_kind=edge_kind,
            )

    for col in range(0, width - 1, 2):
        for side, row, ay in [("top", 0, -1.0), ("bottom", height - 1, (height - 1) * 2.0 + 1.0)]:
            extended = col in {2, 4}
            index = append_stabilizer(
                qubits,
                edges,
                stabilizers,
                index=index,
                sid=f"L3Z{side[0].upper()}{col}",
                aid=f"l3z{col}_{side}",
                kind="Z",
                x=col * 2.0 + 1.0,
                y=ay,
                role=("Z extended merge-boundary stabilizer" if extended else f"Z {side} smooth-boundary stabilizer"),
                members=[col_to_id[(col, row)], col_to_id[(col + 1, row)]],
            )

    for side, col, ax in [("left", 0, -1.0), ("right", width - 1, (width - 1) * 2.0 + 1.0)]:
        index = append_stabilizer(
            qubits,
            edges,
            stabilizers,
            index=index,
            sid=f"L3X{side[0].upper()}0",
            aid=f"l3x0_{side}",
            kind="X",
            x=ax,
            y=1.0,
            role=f"X {side} rough-boundary stabilizer",
            members=[col_to_id[(col, 0)], col_to_id[(col, 1)]],
        )

    for row in range(height - 1):
        for col in range(width - 1):
            edges.append(Edge(col_to_id[(col, row)], col_to_id[(col + 1, row + 1)], "next-nearest", None))
            edges.append(Edge(col_to_id[(col + 1, row)], col_to_id[(col, row + 1)], "next-nearest", None))

    for col in range(2):
        edges.append(Edge(col_to_id[(col, 2)], col_to_id[(col + 1, 2)], "logical-x", None))
    for col in range(4, 6):
        edges.append(Edge(col_to_id[(col, 2)], col_to_id[(col + 1, 2)], "logical-x", None))
    for col in range(width - 1):
        edges.append(Edge(col_to_id[(col, 1)], col_to_id[(col + 1, 1)], "merged-logical-x", None))
    for row in range(height - 1):
        edges.append(Edge(col_to_id[(0, row)], col_to_id[(0, row + 1)], "logical-z", None))
        edges.append(Edge(col_to_id[(4, row)], col_to_id[(4, row + 1)], "logical-z", None))

    assign_coupling_layers(edges)
    return qubits, edges, stabilizers, [
        {"id": "l1", "label": "L1", "detail": "distance-3 logical patch", "x0": -0.9, "x1": 4.9, "y0": -1.0, "y1": 5.0, "color": "blue"},
        {"id": "bridge", "label": "Bridge", "detail": "3 ancilla data qubits", "x0": 5.15, "x1": 6.85, "y0": -1.0, "y1": 5.0, "color": "yellow"},
        {"id": "l2", "label": "L2", "detail": "distance-3 logical patch", "x0": 7.1, "x1": 12.9, "y0": -1.0, "y1": 5.0, "color": "red"},
        {"id": "l3", "label": "Merged L3", "detail": "7x3 rotated code during surgery", "x0": -1.0, "x1": 13.0, "y0": -1.2, "y1": 5.2, "color": "green"},
    ]


def build_layout(distance: int, experiment: str) -> tuple[list[Qubit], list[Edge], list[Stabilizer], list[dict[str, Any]]]:
    if experiment in {"bell-split", "mxx-merge"}:
        return build_surgery_layout(3)
    return build_memory_layout(distance)


def build_schedule(rounds: int, experiment: str) -> list[dict[str, Any]]:
    phase_defs = [
        {
            "phase": "reset",
            "label": "Reset syndrome ancillas",
            "verb": "Reset",
            "target": "All active X/Z syndrome ancillas",
            "circuit": "R on ancilla qubits",
            "detail": "Ancillas are cleared so this round starts with a fresh syndrome workspace.",
        },
        {
            "phase": "basis",
            "label": "Prepare X ancillas with H",
            "verb": "Change basis",
            "target": "X-stabilizer ancillas, including merge checks",
            "circuit": "H on X ancillas",
            "detail": "X checks are measured by rotating their ancillas before and after entangling.",
        },
        {
            "phase": "entangle-0",
            "label": "CNOT layer 1",
            "verb": "Entangle",
            "target": "First scheduled stabilizer coupling",
            "circuit": "CX layer 0",
            "detail": "The first non-conflicting set of data-ancilla couplings is applied across the patch.",
        },
        {
            "phase": "entangle-1",
            "label": "CNOT layer 2",
            "verb": "Entangle",
            "target": "Second scheduled stabilizer coupling",
            "circuit": "CX layer 1",
            "detail": "Boundary checks complete here when they are weight-2; bulk checks continue.",
        },
        {
            "phase": "entangle-2",
            "label": "CNOT layer 3",
            "verb": "Entangle",
            "target": "Third scheduled stabilizer coupling",
            "circuit": "CX layer 2",
            "detail": "Weight-4 bulk and merge checks collect their third data-qubit contribution.",
        },
        {
            "phase": "entangle-3",
            "label": "CNOT layer 4",
            "verb": "Entangle",
            "target": "Fourth scheduled stabilizer coupling",
            "circuit": "CX layer 3",
            "detail": "The final coupling layer completes each weight-4 stabilizer measurement before readout.",
        },
        {
            "phase": "measure",
            "label": "Measure syndrome ancillas",
            "verb": "Measure",
            "target": "All active syndrome ancillas",
            "circuit": "M on ancilla qubits",
            "detail": "Ancilla readout produces this round's X/Z stabilizer syndrome bits.",
        },
        {
            "phase": "detectors",
            "label": "Compare syndrome changes",
            "verb": "Detect",
            "target": "Syndrome measurement record",
            "circuit": "DETECTOR rec[...]",
            "detail": "Detector events mark changes in stabilizer outcomes across the repeated cycle.",
        },
    ]
    steps: list[dict[str, Any]] = []
    if experiment == "bell-split":
        steps.append(
            {
                "round": 0,
                "phase": "l3-init",
                "label": "Prepare merged L3 logical state",
                "verb": "Initialize L3",
                "target": "All 21 data qubits in the 7x3 merged patch",
                "circuit": "prepare data as merged code input",
                "detail": "Bell-state generation starts from the merged 7x3 rotated code L3, matching the lattice-split protocol.",
            }
        )
    if experiment == "mxx-merge":
        steps.append(
            {
                "round": 0,
                "phase": "merge-init",
                "label": "Activate bridge data and merge checks",
                "verb": "Prepare MXX",
                "target": "3 bridge data qubits and 4 X merge stabilizers",
                "circuit": "prepare bridge data; activate merge checks",
                "detail": "For MXX, L1 and L2 are connected through bridge data and new X-type merge stabilizers whose parity gives XL1XL2.",
            }
        )
    for r in range(rounds):
        for definition in phase_defs:
            steps.append({"round": r + 1, **definition})
    if experiment == "mxx-merge":
        steps.append(
            {
                "round": rounds + 1,
                "phase": "mxx-parity",
                "label": "Extract MXX parity",
                "verb": "Logical MXX",
                "target": "Parity of new X merge stabilizers",
                "circuit": "parity(SX merge records)",
                "detail": "The joint logical measurement XL1XL2 is extracted from the parity of the newly established X-type merge checks.",
            }
        )
    if experiment in {"bell-split", "mxx-merge"}:
        steps.append(
            {
                "round": rounds + 1,
                "phase": "split",
                "label": "Turn off merge checks and split the patches",
                "verb": "Split",
                "target": "Bridge data and merge-boundary syndrome qubits",
                "circuit": "MZ bridge data; deactivate X merge checks",
                "detail": "The three bridge data qubits are measured in Z, merge X checks are stopped, and the two distance-3 patches are restored with Pauli-frame updates in post-processing.",
            }
        )
    steps.append(
        {
            "round": rounds + 2 if experiment in {"bell-split", "mxx-merge"} else rounds + 1,
            "phase": "logical",
            "label": "Measure logical observables" if experiment == "bell-split" else "Final data measurement",
            "verb": "Read out",
            "target": "All data qubits" if experiment == "memory" else "Data qubits in L1 and L2",
            "circuit": "M on data qubits + OBSERVABLE_INCLUDE",
            "detail": (
                "Logical Bell-state observables are estimated after split, with Pauli-frame corrections handled in post-processing."
                if experiment == "bell-split"
                else "The data plane is measured to close the experiment and report the logical observable."
            ),
        }
    )
    return steps


def build_circuit_text(
    qubits: list[Qubit],
    edges: list[Edge],
    stabilizers: list[Stabilizer],
    rounds: int,
    measurement_error: float,
    experiment: str,
) -> str:
    lines: list[str] = []
    data = [q for q in qubits if q.kind == "data"]
    ancillas = [q for q in qubits if q.kind == "ancilla"]
    qubit_by_id = {q.id: q for q in qubits}
    stabilizer_by_ancilla = {s.ancilla: s for s in stabilizers}
    x_ancillas = [q for q in ancillas if q.role.startswith("X")]
    if experiment in {"bell-split", "mxx-merge"}:
        lines.append("# rotated-surface-code lattice-surgery merge example")
        lines.append("# Z merge-boundary ancillas bridge the facing rough boundaries during the repeated syndrome cycle.")
    else:
        lines.append("# rotated-surface-code memory experiment")
        lines.append("# Weight-2 boundary and weight-4 bulk stabilizers are extracted with up to 4 CNOT layers.")
    for q in qubits:
        lines.append(f"QUBIT_COORDS({q.x:g}, {q.y:g}) {q.index}")
    lines.append("R " + " ".join(str(q.index) for q in data))
    lines.append("TICK")

    for round_index in range(rounds):
        lines.append("R " + " ".join(str(q.index) for q in ancillas))
        if x_ancillas:
            lines.append("H " + " ".join(str(q.index) for q in x_ancillas))
        lines.append("TICK")

        for layer in range(4):
            cnot_terms: list[str] = []
            for edge in edges:
                if edge.kind not in {"stabilizer", "merge"} or edge.layer != layer:
                    continue
                stab = stabilizer_by_ancilla[edge.source]
                ancilla = qubit_by_id[edge.source]
                data_qubit = qubit_by_id[edge.target]
                if stab.kind == "X":
                    cnot_terms.extend([str(ancilla.index), str(data_qubit.index)])
                else:
                    cnot_terms.extend([str(data_qubit.index), str(ancilla.index)])
            if cnot_terms:
                lines.append("CX " + " ".join(cnot_terms))
            lines.append("TICK")

        if x_ancillas:
            lines.append("H " + " ".join(str(q.index) for q in x_ancillas))
        if measurement_error > 0:
            lines.append(f"X_ERROR({measurement_error:g}) " + " ".join(str(q.index) for q in ancillas))
        lines.append("M " + " ".join(str(q.index) for q in ancillas))
        for i, stab in enumerate(stabilizers):
            lines.append(f"DETECTOR({stab.x:g}, {stab.y:g}, {round_index:g}) rec[-{len(stabilizers) - i}]")
        lines.append("TICK")

    lines.append("M " + " ".join(str(q.index) for q in data))
    lines.append("OBSERVABLE_INCLUDE(0) rec[-1]")
    return "\n".join(lines) + "\n"


def run_samples(circuit_text: str, shots: int, fallback_bits: int) -> dict[str, Any]:
    if stim is None:
        rng = random.Random(7)
        return {
            "stimAvailable": False,
            "shots": [
                "".join("1" if rng.random() < 0.08 else "0" for _ in range(fallback_bits))
                for _ in range(min(shots, 12))
            ],
        }

    circuit = stim.Circuit(circuit_text)
    sampler = circuit.compile_sampler()
    samples = sampler.sample(shots=min(shots, 12))
    return {
        "stimAvailable": True,
        "shots": ["".join("1" if bit else "0" for bit in row) for row in samples],
    }


def simulation_payload(query: dict[str, list[str]]) -> dict[str, Any]:
    distance = 3
    rounds = clamp_int(query.get("rounds", [None])[0], 3, 1, 9)
    shots = clamp_int(query.get("shots", [None])[0], 8, 1, 100)
    measurement_error = clamp_float(query.get("measurementError", [None])[0], 0.01, 0.0, 0.2)
    experiment = query.get("experiment", ["memory"])[0]
    if experiment == "surgery":
        experiment = "mxx-merge"
    if experiment not in {"memory", "bell-split", "mxx-merge"}:
        experiment = "memory"
    qubits, edges, stabilizers, regions = build_layout(distance, experiment)
    circuit_text = build_circuit_text(qubits, edges, stabilizers, rounds, measurement_error, experiment)
    schedule = build_schedule(rounds, experiment)
    data_count = len([q for q in qubits if q.kind == "data"])
    samples = run_samples(circuit_text, shots, len(stabilizers) * rounds + data_count)

    return {
        "params": {
            "experiment": experiment,
            "distance": distance,
            "rounds": rounds,
            "shots": shots,
            "measurementError": measurement_error,
        },
        "stimAvailable": samples["stimAvailable"],
        "qubits": [asdict(q) for q in qubits],
        "edges": [asdict(e) for e in edges],
        "stabilizers": [asdict(s) for s in stabilizers],
        "regions": regions,
        "schedule": schedule,
        "circuit": circuit_text,
        "samples": samples["shots"],
        "summary": {
            "logicalPatches": 2 if experiment in {"bell-split", "mxx-merge"} else 1,
            "dataQubits": data_count,
            "ancillaQubits": len(stabilizers),
            "topologyEdges": len(edges),
            "circuitMoments": len(schedule),
            "approxLogicalDiameter": math.sqrt(2) * (distance - 1),
        },
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/simulation":
            payload = simulation_payload(parse_qs(parsed.query))
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/healthz":
            body = b"ok\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()


def main() -> None:
    parser = argparse.ArgumentParser(description="Surface-code topology visualizer")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Serving on http://{args.host}:{args.port}")
    print(f"Stim backend available: {stim is not None}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
