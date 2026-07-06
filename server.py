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


def data_id(x: int, y: int) -> str:
    return f"d{x}_{y}"


def ancilla_id(kind: str, x: int, y: int) -> str:
    return f"{kind.lower()}{x}_{y}"


def build_layout(distance: int) -> tuple[list[Qubit], list[Edge], list[Stabilizer]]:
    qubits: list[Qubit] = []
    edges: list[Edge] = []
    stabilizers: list[Stabilizer] = []
    index = 0

    for y in range(distance):
        for x in range(distance):
            qubits.append(Qubit(data_id(x, y), index, "data", x * 2.0, y * 2.0, "logical patch"))
            index += 1

    for y in range(distance - 1):
        for x in range(distance - 1):
            kind = "X" if (x + y) % 2 == 0 else "Z"
            aid = ancilla_id(kind, x, y)
            ax = x * 2.0 + 1.0
            ay = y * 2.0 + 1.0
            members = [data_id(x, y), data_id(x + 1, y), data_id(x, y + 1), data_id(x + 1, y + 1)]
            qubits.append(Qubit(aid, index, "ancilla", ax, ay, f"{kind} stabilizer"))
            index += 1
            stabilizers.append(Stabilizer(f"{kind}{x}_{y}", kind, aid, members, ax, ay))
            for layer, did in enumerate(members):
                edges.append(Edge(aid, did, "stabilizer", layer))

    for y in range(distance - 1):
        for x in range(distance - 1):
            edges.append(Edge(data_id(x, y), data_id(x + 1, y + 1), "next-nearest", None))
            edges.append(Edge(data_id(x + 1, y), data_id(x, y + 1), "next-nearest", None))

    return qubits, edges, stabilizers


def build_schedule(rounds: int) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for r in range(rounds):
        steps.extend(
            [
                {"round": r + 1, "phase": "reset", "label": "Reset syndrome ancillas"},
                {"round": r + 1, "phase": "basis", "label": "Prepare X ancillas with H"},
                {"round": r + 1, "phase": "entangle-0", "label": "Layer 0: north-west data coupling"},
                {"round": r + 1, "phase": "entangle-1", "label": "Layer 1: north-east data coupling"},
                {"round": r + 1, "phase": "entangle-2", "label": "Layer 2: south-west data coupling"},
                {"round": r + 1, "phase": "entangle-3", "label": "Layer 3: south-east data coupling"},
                {"round": r + 1, "phase": "measure", "label": "Measure syndrome ancillas"},
                {"round": r + 1, "phase": "detectors", "label": "Compare syndrome changes"},
            ]
        )
    steps.append({"round": rounds + 1, "phase": "logical", "label": "Final data measurement"})
    return steps


def build_circuit_text(
    qubits: list[Qubit],
    stabilizers: list[Stabilizer],
    rounds: int,
    measurement_error: float,
) -> str:
    lines: list[str] = []
    data = [q for q in qubits if q.kind == "data"]
    ancillas = [q for q in qubits if q.kind == "ancilla"]
    x_ancillas = [q for q in ancillas if q.id.startswith("x")]
    lines.append("# square-lattice surface-code syndrome extraction")
    lines.append("# NNN diagonal edges are visualized as hardware topology; stabilizer CNOTs use 4 layers.")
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
            for stab in stabilizers:
                ancilla = next(q for q in ancillas if q.id == stab.ancilla)
                data_qubit = next(q for q in data if q.id == stab.data[layer])
                if stab.kind == "X":
                    cnot_terms.extend([str(ancilla.index), str(data_qubit.index)])
                else:
                    cnot_terms.extend([str(data_qubit.index), str(ancilla.index)])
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
    distance = clamp_int(query.get("distance", [None])[0], 5, 3, 9)
    rounds = clamp_int(query.get("rounds", [None])[0], 3, 1, 9)
    shots = clamp_int(query.get("shots", [None])[0], 8, 1, 100)
    measurement_error = clamp_float(query.get("measurementError", [None])[0], 0.01, 0.0, 0.2)

    qubits, edges, stabilizers = build_layout(distance)
    circuit_text = build_circuit_text(qubits, stabilizers, rounds, measurement_error)
    samples = run_samples(circuit_text, shots, len(stabilizers) * rounds + distance * distance)

    return {
        "params": {
            "distance": distance,
            "rounds": rounds,
            "shots": shots,
            "measurementError": measurement_error,
        },
        "stimAvailable": samples["stimAvailable"],
        "qubits": [asdict(q) for q in qubits],
        "edges": [asdict(e) for e in edges],
        "stabilizers": [asdict(s) for s in stabilizers],
        "schedule": build_schedule(rounds),
        "circuit": circuit_text,
        "samples": samples["shots"],
        "summary": {
            "dataQubits": distance * distance,
            "ancillaQubits": len(stabilizers),
            "topologyEdges": len(edges),
            "circuitMoments": rounds * 7 + 2,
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
