const state = {
  payload: null,
  step: 0,
  playing: false,
  timer: null,
};

const $ = (id) => document.getElementById(id);

const controls = {
  experiment: $("experiment"),
  rounds: $("rounds"),
  measurementError: $("measurementError"),
  shots: $("shots"),
  showNnn: $("showNnn"),
  showLogical: $("showLogical"),
  showLayers: $("showLayers"),
  speed: $("speed"),
  stepScrubber: $("stepScrubber"),
};

function phaseLayer(phase) {
  const match = phase.match(/^entangle-(\d)$/);
  return match ? Number(match[1]) : null;
}

function activeStep() {
  return state.payload?.schedule[state.step] ?? null;
}

async function loadSimulation() {
  $("roundsOut").value = controls.rounds.value;
  $("measurementErrorOut").value = Number(controls.measurementError.value).toFixed(3);

  const params = new URLSearchParams({
    experiment: controls.experiment.value,
    distance: "3",
    rounds: controls.rounds.value,
    measurementError: controls.measurementError.value,
    shots: controls.shots.value,
  });
  const response = await fetch(`/api/simulation?${params}`);
  state.payload = await response.json();
  state.step = Math.min(state.step, state.payload.schedule.length - 1);
  renderAll();
}

function renderAll() {
  renderStatus();
  renderMetrics();
  renderTimeline();
  renderSchedule();
  renderOperation();
  renderRegionLegend();
  renderCircuit();
  renderSamples();
  drawLattice();
}

function renderRegionLegend() {
  const root = $("regionLegend");
  root.innerHTML = "";
  const regions = state.payload.regions ?? [];
  root.classList.toggle("empty", regions.length <= 1);
  regions.forEach((region) => {
    if (!region.id) return;
    const item = document.createElement("div");
    item.className = `region-chip ${region.color ?? "green"}`;
    item.innerHTML = `<strong>${region.label}</strong><span>${region.detail ?? ""}</span>`;
    root.appendChild(item);
  });
}

function renderStatus() {
  const dot = $("stimStatus");
  dot.classList.toggle("on", state.payload.stimAvailable);
  dot.classList.toggle("off", !state.payload.stimAvailable);
  $("stimLabel").textContent = state.payload.stimAvailable
    ? "Stim backend active"
    : "Stim not installed, deterministic fallback shown";
}

function renderMetrics() {
  const summary = state.payload.summary;
  $("logicalPatches").textContent = summary.logicalPatches;
  $("dataQubits").textContent = summary.dataQubits;
  $("ancillaQubits").textContent = summary.ancillaQubits;
  $("topologyEdges").textContent = summary.topologyEdges;
  $("circuitMoments").textContent = summary.circuitMoments;
}

function renderSchedule() {
  const list = $("schedule");
  list.innerHTML = "";
  state.payload.schedule.forEach((item, index) => {
    const row = document.createElement("li");
    row.className = index === state.step ? "active" : "";
    row.innerHTML = `<strong>R${item.round} · ${item.verb}</strong><span>${item.label}</span>`;
    row.addEventListener("click", () => {
      state.step = index;
      renderAll();
    });
    list.appendChild(row);
  });
  const step = activeStep();
  $("stepLabel").textContent = step ? `Round ${step.round}: ${step.label}` : "";
}

function renderTimeline() {
  const total = state.payload.schedule.length;
  controls.stepScrubber.max = String(Math.max(0, total - 1));
  controls.stepScrubber.value = String(state.step);
  $("stepOut").value = `Step ${state.step + 1} / ${total}`;
}

function renderOperation() {
  const step = activeStep();
  if (!step) return;
  $("operationVerb").textContent = step.verb;
  $("operationTarget").textContent = step.target;
  $("operationDetail").textContent = step.detail;
  $("operationCircuit").textContent = step.circuit;
}

function renderCircuit() {
  $("circuit").textContent = state.payload.circuit;
}

function renderSamples() {
  const root = $("samples");
  root.innerHTML = "";
  state.payload.samples.forEach((sample, index) => {
    const row = document.createElement("div");
    row.className = "sample-row";
    row.textContent = `${String(index + 1).padStart(2, "0")}  ${sample}`;
    root.appendChild(row);
  });
}

function layoutBounds(qubits) {
  const xs = qubits.map((q) => q.x);
  const ys = qubits.map((q) => q.y);
  return {
    minX: Math.min(...xs),
    maxX: Math.max(...xs),
    minY: Math.min(...ys),
    maxY: Math.max(...ys),
  };
}

function activeQubitIds(payload, current) {
  if (!current) return new Set();
  if (current.phase === "logical") {
    return new Set(payload.qubits.filter((q) => q.kind === "data").map((q) => q.id));
  }
  if (current.phase === "basis") {
    return new Set(payload.qubits.filter((q) => q.role.startsWith("X")).map((q) => q.id));
  }
  if (current.phase === "reset" || current.phase === "measure") {
    return new Set(payload.qubits.filter((q) => q.kind === "ancilla").map((q) => q.id));
  }
  if (current.phase === "merge-init" || current.phase === "split" || current.phase === "l3-init" || current.phase === "mxx-parity") {
    return new Set(
      payload.qubits
        .filter((q) => q.role.includes("merge-boundary") || q.role.includes("merge ancilla data"))
        .map((q) => q.id),
    );
  }
  if (current.phase === "detectors") {
    return new Set(payload.qubits.filter((q) => q.kind === "ancilla").map((q) => q.id));
  }
  const layer = phaseLayer(current.phase);
  if (layer === null) return new Set();
  const ids = new Set();
  payload.edges
    .filter((edge) => (edge.kind === "stabilizer" || edge.kind === "merge") && edge.layer === layer)
    .forEach((edge) => {
      ids.add(edge.source);
      ids.add(edge.target);
    });
  return ids;
}

function drawLattice() {
  const canvas = $("lattice");
  const ctx = canvas.getContext("2d");
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.floor(rect.width * dpr);
  canvas.height = Math.floor(rect.height * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, rect.width, rect.height);

  const payload = state.payload;
  if (!payload) return;

  const bounds = layoutBounds(payload.qubits);
  const pad = Math.max(42, Math.min(rect.width, rect.height) * 0.09);
  const scale = Math.min(
    (rect.width - pad * 2) / Math.max(1, bounds.maxX - bounds.minX),
    (rect.height - pad * 2) / Math.max(1, bounds.maxY - bounds.minY),
  );
  const offsetX = (rect.width - (bounds.maxX - bounds.minX) * scale) / 2;
  const offsetY = (rect.height - (bounds.maxY - bounds.minY) * scale) / 2;
  const point = (q) => ({
    x: offsetX + (q.x - bounds.minX) * scale,
    y: offsetY + (q.y - bounds.minY) * scale,
  });
  const byId = new Map(payload.qubits.map((q) => [q.id, q]));
  const current = activeStep();
  const activeLayer = current ? phaseLayer(current.phase) : null;
  const activeIds = activeQubitIds(payload, current);
  const surgeryActive =
    current?.phase === "merge-init" ||
    current?.phase === "split" ||
    current?.phase === "l3-init" ||
    current?.phase === "mxx-parity";

  [...payload.regions]
    .sort((a, b) => (a.id === "l3" ? -1 : b.id === "l3" ? 1 : 0))
    .forEach((region) => {
    if (region.x0 == null) return;
    const x0 = offsetX + (region.x0 - bounds.minX) * scale;
    const x1 = offsetX + (region.x1 - bounds.minX) * scale;
    const y0 = offsetY + (region.y0 - bounds.minY) * scale;
    const y1 = offsetY + (region.y1 - bounds.minY) * scale;
    const palette = {
      blue: "rgba(116, 167, 255, 0.08)",
      red: "rgba(255, 121, 112, 0.08)",
      yellow: "rgba(240, 195, 91, 0.12)",
      green: "rgba(91, 214, 158, 0.06)",
    };
    const border = {
      blue: "rgba(116, 167, 255, 0.35)",
      red: "rgba(255, 121, 112, 0.35)",
      yellow: "rgba(240, 195, 91, 0.48)",
      green: "rgba(91, 214, 158, 0.28)",
    };
    ctx.fillStyle = palette[region.color] ?? palette.green;
    ctx.strokeStyle =
      surgeryActive && (region.id === "bridge" || region.id === "l3")
        ? "rgba(240, 195, 91, 0.85)"
        : border[region.color] ?? border.green;
    ctx.lineWidth = surgeryActive && (region.id === "bridge" || region.id === "l3") ? 3 : 1.4;
    ctx.setLineDash(region.id === "l3" ? [10, 8] : []);
    ctx.beginPath();
    ctx.rect(x0, y0, x1 - x0, y1 - y0);
    ctx.fill();
    ctx.stroke();
  });
  ctx.setLineDash([]);

  ctx.fillStyle = "rgba(154, 172, 161, 0.72)";
  ctx.font = "13px ui-monospace, Menlo, Consolas, monospace";
  payload.regions.forEach((region) => {
    const labelX = region.x ?? region.x0 ?? 0;
    const labelY = region.y ?? region.y0 ?? 0;
    const x = offsetX + (labelX - bounds.minX) * scale + 6;
    const y = offsetY + (labelY - bounds.minY) * scale + 16;
    ctx.fillText(region.label, x, Math.max(18, y));
  });

  ctx.lineCap = "round";
  payload.edges.forEach((edge) => {
    if (edge.kind === "next-nearest" && !controls.showNnn.checked) return;
    if (
      (edge.kind === "logical-x" || edge.kind === "logical-z" || edge.kind === "merged-logical-x") &&
      !controls.showLogical.checked
    )
      return;
    if (
      (edge.kind === "stabilizer" || edge.kind === "merge") &&
      activeLayer !== null &&
      controls.showLayers.checked &&
      edge.layer !== activeLayer
    )
      return;
    const a = point(byId.get(edge.source));
    const b = point(byId.get(edge.target));
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    if (edge.kind === "logical-x") {
      ctx.strokeStyle = "rgba(91, 214, 158, 0.72)";
      ctx.lineWidth = 5;
      ctx.setLineDash([]);
    } else if (edge.kind === "merged-logical-x") {
      ctx.strokeStyle = "rgba(91, 214, 158, 0.9)";
      ctx.lineWidth = 7;
      ctx.setLineDash([10, 6]);
    } else if (edge.kind === "logical-z") {
      ctx.strokeStyle = "rgba(240, 195, 91, 0.76)";
      ctx.lineWidth = 5;
      ctx.setLineDash([]);
    } else if (edge.kind === "next-nearest") {
      ctx.strokeStyle = "rgba(240, 195, 91, 0.34)";
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 7]);
    } else if (edge.kind === "merge") {
      const active = activeLayer === edge.layer;
      ctx.strokeStyle = active ? "rgba(240, 195, 91, 0.98)" : "rgba(240, 195, 91, 0.36)";
      ctx.lineWidth = active ? 5 : 2.5;
      ctx.setLineDash([]);
    } else {
      const active = activeLayer === edge.layer;
      ctx.strokeStyle = active ? "rgba(91, 214, 158, 0.95)" : "rgba(116, 167, 255, 0.22)";
      ctx.lineWidth = active ? 4 : 2;
      ctx.setLineDash([]);
    }
    ctx.stroke();
  });
  ctx.setLineDash([]);

  payload.stabilizers.forEach((stab) => {
    const center = point(byId.get(stab.ancilla));
    ctx.beginPath();
    ctx.arc(center.x, center.y, Math.max(18, scale * 0.24), 0, Math.PI * 2);
    ctx.fillStyle = stab.kind === "X" ? "rgba(116, 167, 255, 0.16)" : "rgba(255, 121, 112, 0.14)";
    ctx.fill();
  });

  payload.qubits.forEach((q) => {
    const p = point(q);
    const radius = q.kind === "data" ? Math.max(7, scale * 0.08) : Math.max(9, scale * 0.1);
    if (activeIds.has(q.id)) {
      ctx.beginPath();
      ctx.arc(p.x, p.y, radius + 9, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(91, 214, 158, 0.22)";
      ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
    ctx.fillStyle =
      q.role.includes("merge ancilla data")
        ? "#f0c35b"
        : q.kind === "data"
          ? "#edf3ee"
          : q.role.startsWith("X")
            ? "#74a7ff"
            : "#ff7970";
    ctx.fill();
    ctx.strokeStyle = "#111412";
    ctx.lineWidth = 2;
    ctx.stroke();
  });

  ctx.fillStyle = "rgba(237, 243, 238, 0.78)";
  ctx.font = "12px ui-monospace, Menlo, Consolas, monospace";
  payload.qubits.forEach((q) => {
    if (q.kind !== "ancilla") return;
    const p = point(q);
    ctx.fillText(q.role.startsWith("X") ? "X" : "Z", p.x + 10, p.y - 10);
  });
}

function advance(delta) {
  if (!state.payload) return;
  state.step = (state.step + delta + state.payload.schedule.length) % state.payload.schedule.length;
  renderAll();
}

function setPlaying(value) {
  state.playing = value;
  $("playIcon").textContent = value ? "Ⅱ" : "▶";
  $("playText").textContent = value ? "Pause" : "Play";
  $("playPause").classList.toggle("playing", value);
  if (state.timer) clearInterval(state.timer);
  state.timer = value ? setInterval(() => advance(1), Number(controls.speed.value)) : null;
}

Object.values(controls).forEach((input) => {
  input.addEventListener("input", () => {
    if (input === controls.stepScrubber) {
      state.step = Number(controls.stepScrubber.value);
      renderAll();
      return;
    }
    if (input === controls.speed) {
      if (state.playing) setPlaying(true);
      return;
    }
    if (input.type === "checkbox") {
      renderAll();
      return;
    }
    loadSimulation();
  });
});

$("prevStep").addEventListener("click", () => advance(-1));
$("nextStep").addEventListener("click", () => advance(1));
$("playPause").addEventListener("click", () => setPlaying(!state.playing));
$("copyCircuit").addEventListener("click", async () => {
  await navigator.clipboard.writeText(state.payload.circuit);
});
window.addEventListener("resize", drawLattice);

loadSimulation();
