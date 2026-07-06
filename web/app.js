const state = {
  payload: null,
  step: 0,
  playing: false,
  timer: null,
};

const $ = (id) => document.getElementById(id);

const controls = {
  distance: $("distance"),
  rounds: $("rounds"),
  measurementError: $("measurementError"),
  shots: $("shots"),
  showNnn: $("showNnn"),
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
  $("distanceOut").value = controls.distance.value;
  $("roundsOut").value = controls.rounds.value;
  $("measurementErrorOut").value = Number(controls.measurementError.value).toFixed(3);

  const params = new URLSearchParams({
    distance: controls.distance.value,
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
  renderCircuit();
  renderSamples();
  drawLattice();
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
    row.textContent = `R${item.round} · ${item.label}`;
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

  ctx.lineCap = "round";
  payload.edges.forEach((edge) => {
    if (edge.kind === "next-nearest" && !controls.showNnn.checked) return;
    if (edge.kind === "stabilizer" && activeLayer !== null && controls.showLayers.checked && edge.layer !== activeLayer) return;
    const a = point(byId.get(edge.source));
    const b = point(byId.get(edge.target));
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    if (edge.kind === "next-nearest") {
      ctx.strokeStyle = "rgba(240, 195, 91, 0.34)";
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 7]);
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
    ctx.beginPath();
    ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
    ctx.fillStyle =
      q.kind === "data" ? "#edf3ee" : q.id.startsWith("x") ? "#74a7ff" : "#ff7970";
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
    ctx.fillText(q.id.startsWith("x") ? "X" : "Z", p.x + 10, p.y - 10);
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
