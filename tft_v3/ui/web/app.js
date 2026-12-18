/* TFT Tool V3 Frontend Controller */

const state = {
  config: null,
  library: null,
  recipes: { components: [], recipes: [] },
  comps: [],
  diagnostics: null,
  live: null,
  scoutReports: [],
  costFilter: "all",
  champQuery: "",
  selectedCompId: null,
  draftComp: null,
  selectedHex: null, // {row, col}
  recipeCompFilter: null,
  libTab: "champions",
  libQuery: "",
};

const STATE_DOT_COLORS = {
  idle: "#94a3b8",
  rolling: "#22c55e",
  all_in: "#ef4444",
  buying: "#eab308",
  leveling: "#38bdf8",
  waiting: "#f59e0b",
  paused: "#f97316",
  board: "#a855f7",
  decoy: "#ec4899",
  scouting: "#06b6d4",
  equipping: "#10b981",
  error: "#dc2626",
};

async function api(method, payload = {}) {
  const resp = await fetch(`/api/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

function toast(msg) {
  const wrap = document.getElementById("toastWrap");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function imgUrl(rel) {
  if (!rel) return "";
  return `/cache/img/${rel.replace(/^\/+/, "")}`;
}

function champByName(name) {
  if (!state.library || !state.library.champions) return null;
  return state.library.champions.find((c) => c.name === name) || null;
}

function itemById(id) {
  const rec = state.recipes.recipes.find((r) => r.id === id);
  if (rec) return rec;
  const comp = state.recipes.components.find((c) => c.id === id);
  if (comp) return comp;
  if (state.library && state.library.items) {
    const it = state.library.items.find((x) => x.id === id);
    if (it) return { id: it.id, name_vi: it.name, img: it.img };
  }
  return null;
}

/* ---------- Navigation ---------- */
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
  });
});

/* ---------- Topbar & Live Sync ---------- */
function renderLive() {
  const live = state.live;
  if (!live) return;
  const dot = document.getElementById("statusDot");
  dot.style.background = STATE_DOT_COLORS[live.state] || "#94a3b8";
  document.getElementById("statusText").textContent = live.status_text || "Sẵn sàng";

  const tr = live.tracker || {};
  document.getElementById("hudGold").textContent = tr.gold ?? "--";
  document.getElementById("hudLevel").textContent = tr.level ?? "--";
  document.getElementById("hudStage").textContent = tr.stage || "--";
  document.getElementById("hudRolls").textContent = tr.rolls_done ?? 0;

  const btnRoll = document.getElementById("btnToggleRoll");
  const kRoll = (state.config?.keys?.toggle_roll || "f3").toUpperCase();
  btnRoll.textContent = live.rolling ? `Đang Chạy — Tắt (${kRoll})` : `Bật Auto Roll (${kRoll})`;
  btnRoll.className = live.rolling ? "btn btn-danger" : "btn btn-primary";

  // Live 5 shop slots
  const strip = document.getElementById("shopStrip");
  const slots = tr.slots || [];
  const targets = state.config?.targets || {};
  if (slots.length === 5) {
    strip.innerHTML = slots
      .map((s) => {
        const isHit = s.champion && targets[s.champion];
        const cls = s.empty ? "shop-slot empty" : isHit ? "shop-slot hit" : "shop-slot";
        const label = s.empty
          ? `Ô ${s.index + 1}: Trống`
          : s.champion
          ? `${s.champion} (${s.cost}g · ${Math.round(s.score)}%)`
          : `Ô ${s.index + 1}: ${s.raw_text || "?"}`;
        return `<div class="${cls}">${escapeHtml(label)}</div>`;
      })
      .join("");
  }

  renderTargets();
  renderLogs();
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ---------- Tab 1: Auto Roll & Champions ---------- */
function renderStrategyForm() {
  const cfg = state.config;
  if (!cfg) return;
  document.getElementById("chkDryRun").checked = !!cfg.dry_run;
  document.getElementById("chkOverlayTop").checked = !!cfg.overlay?.enabled;

  const st = cfg.strategy || {};
  document.getElementById("selEcon").value = st.econ || "fixed";
  document.getElementById("inpMinGold").value = st.min_gold ?? 10;
  document.getElementById("inpInterestCap").value = st.interest_cap ?? 50;
  document.getElementById("inpLevelTo").value = st.level_to ?? 0;
  document.getElementById("inpMaxRolls").value = st.max_rolls ?? 120;
  const rg = st.roll_gate || {};
  document.getElementById("inpGate4").value = rg["4"] || "";
  document.getElementById("inpGate5").value = rg["5"] || "";

  // Sidebar kbd hints
  const ks = cfg.keys || {};
  document.getElementById("kbdRoll").textContent = (ks.toggle_roll || "f3").toUpperCase();
  document.getElementById("kbdDeploy").textContent = (ks.deploy_comp || "f9").toUpperCase();
  document.getElementById("kbdFlip").textContent = (ks.board_flip || "f5").toUpperCase();
  document.getElementById("kbdEquip").textContent = (ks.item_equip || "f8").toUpperCase();
  document.getElementById("btnKill").textContent = `Dừng (${(ks.kill || "f12").toUpperCase()})`;
}

function renderTargets() {
  const list = document.getElementById("targetsList");
  const targets = state.config?.targets || {};
  const prog = state.live?.tracker?.progress || {};
  const entries = Object.entries(targets);
  if (!entries.length) {
    list.innerHTML = `<div class="muted small">Chưa chọn tướng mục tiêu nào. Click tướng bên dưới hoặc áp dụng từ tab Đội Hình.</div>`;
    return;
  }
  list.innerHTML = entries
    .map(([name, want]) => {
      const ch = champByName(name);
      const have = prog[name]?.have || 0;
      const img = ch?.img ? `<img src="${imgUrl(ch.img)}" alt="" />` : "";
      return `
      <div class="target-row">
        <div class="target-left">
          ${img}
          <div>
            <strong>${escapeHtml(name)}</strong>
            <div class="muted" style="font-size:11px">${state.config.champions?.[name] || "?"} vàng</div>
          </div>
        </div>
        <div class="target-controls">
          <span class="prog-badge" title="Đã mua / Mục tiêu">${have}/${want}</span>
          <button class="cnt-btn" onclick="changeTarget('${escapeAttr(name)}', -1)">-</button>
          <button class="cnt-btn" onclick="changeTarget('${escapeAttr(name)}', 1)">+</button>
          <button class="btn btn-ghost btn-xs" onclick="setTargetExact('${escapeAttr(name)}', 3)">2★</button>
          <button class="btn btn-ghost btn-xs" onclick="setTargetExact('${escapeAttr(name)}', 9)">3★</button>
          <button class="btn btn-danger btn-xs" onclick="setTargetExact('${escapeAttr(name)}', 0)">×</button>
        </div>
      </div>`;
    })
    .join("");
}

function escapeAttr(s) {
  return String(s).replace(/\\/g, "\\\\").replace(/'/g, "\\'");
}

window.changeTarget = async (name, delta) => {
  const targets = { ...(state.config.targets || {}) };
  const next = Math.max(0, Math.min(9, (targets[name] || 0) + delta));
  if (next <= 0) delete targets[name];
  else targets[name] = next;
  const res = await api("set_targets", { targets });
  state.config.targets = res.targets;
  renderTargets();
  renderChampionGrid();
};

window.setTargetExact = async (name, count) => {
  const targets = { ...(state.config.targets || {}) };
  if (count <= 0) delete targets[name];
  else targets[name] = count;
  const res = await api("set_targets", { targets });
  state.config.targets = res.targets;
  renderTargets();
  renderChampionGrid();
};

function renderChampionGrid() {
  const grid = document.getElementById("champGrid");
  const champsMap = state.config?.champions || {};
  const targets = state.config?.targets || {};
  const q = state.champQuery.toLowerCase();

  const items = Object.entries(champsMap)
    .map(([name, cost]) => ({ name, cost, meta: champByName(name) }))
    .filter((c) => (state.costFilter === "all" || String(c.cost) === state.costFilter))
    .filter((c) => !q || c.name.toLowerCase().includes(q))
    .sort((a, b) => a.cost - b.cost || a.name.localeCompare(b.name));

  grid.innerHTML = items
    .map((c) => {
      const sel = targets[c.name] ? "selected" : "";
      const img = c.meta?.img ? `<img src="${imgUrl(c.meta.img)}" alt="" loading="lazy" />` : "";
      const badge = targets[c.name] ? `×${targets[c.name]}` : `${c.cost}g`;
      return `
      <div class="champ-card border-c${c.cost} ${sel}" onclick="toggleChampion('${escapeAttr(c.name)}')">
        <span class="ccost">${badge}</span>
        ${img}
        <div class="cname">${escapeHtml(c.name)}</div>
      </div>`;
    })
    .join("");
}

window.toggleChampion = async (name) => {
  const targets = { ...(state.config.targets || {}) };
  if (targets[name]) {
    targets[name] = Math.min(9, targets[name] + 1);
  } else {
    targets[name] = 3; // Default 3 copies (2-star)
  }
  const res = await api("set_targets", { targets });
  state.config.targets = res.targets;
  renderTargets();
  renderChampionGrid();
};

/* ---------- Tab 2: Team Builder / Comps ---------- */
function renderCompList() {
  const el = document.getElementById("compList");
  if (!state.comps.length) {
    el.innerHTML = `<div class="muted small">Chưa có đội hình nào. Bấm "+ Tạo Mới".</div>`;
    return;
  }
  el.innerHTML = state.comps
    .map((c) => {
      const active = c.id === state.selectedCompId ? "active" : "";
      const usingTag = c.id === state.config?.strategy?.active_comp_id ? " · [Đang dùng]" : "";
      return `
      <div class="comp-item ${active}" onclick="selectComp('${escapeAttr(c.id)}')">
        <div class="comp-item-title">${escapeHtml(c.name)}${usingTag}</div>
        <div class="comp-item-sub">${c.playstyle.toUpperCase()} · Lv ${c.target_level} · ${c.units.length} tướng</div>
      </div>`;
    })
    .join("");
}

window.selectComp = (id) => {
  state.selectedCompId = id;
  const found = state.comps.find((c) => c.id === id);
  state.draftComp = found ? JSON.parse(JSON.stringify(found)) : null;
  state.selectedHex = null;
  renderCompList();
  renderCompEditor();
};

function renderCompEditor() {
  const c = state.draftComp;
  if (!c) return;
  document.getElementById("compName").value = c.name || "";
  document.getElementById("compPlaystyle").value = c.playstyle || "fast8";
  document.getElementById("compLevel").value = c.target_level ?? 8;
  document.getElementById("compMinGold").value = c.min_gold ?? 10;
  document.getElementById("compNotes").value = c.notes || "";

  const unitAt = {};
  (c.units || []).forEach((u) => {
    unitAt[`${u.row},${u.col}`] = u;
  });

  const board = document.getElementById("compHexBoard");
  let html = "";
  for (let r = 0; r < 4; r++) {
    html += `<div class="hex-row ${r % 2 === 1 ? "odd" : ""}">`;
    for (let col = 0; col < 7; col++) {
      const u = unitAt[`${r},${col}`];
      const isSel = state.selectedHex && state.selectedHex.row === r && state.selectedHex.col === col;
      const cls = `hex-cell ${u ? "filled" : ""} ${isSel ? "selected" : ""}`;
      let inner = `<span class="hex-coord">${r},${col}</span>`;
      if (u) {
        const meta = champByName(u.champion);
        if (meta?.img) inner += `<img class="unit-img" src="${imgUrl(meta.img)}" alt="" />`;
        inner += `<div class="hex-name">${escapeHtml(u.champion)}</div>`;
        if (u.items && u.items.length) {
          inner += `<div class="hex-items-mini">${u.items
            .map((iid) => {
              const it = itemById(iid);
              return it?.img ? `<img src="${imgUrl(it.img)}" title="${escapeHtml(it.name_vi || iid)}" />` : "";
            })
            .join("")}</div>`;
        }
      } else {
        inner += `<span class="muted" style="font-size:10px">+</span>`;
      }
      html += `<div class="${cls}" onclick="selectHex(${r}, ${col})">${inner}</div>`;
    }
    html += `</div>`;
  }
  board.innerHTML = html;
  renderHexInspector();
}

window.selectHex = (row, col) => {
  state.selectedHex = { row, col };
  renderCompEditor();
};

function renderHexInspector() {
  const box = document.getElementById("hexInspector");
  if (!state.draftComp || !state.selectedHex) {
    box.innerHTML = `<div class="muted">Click vào một ô trên bàn cờ 4×7 phía trên để gán tướng và trang bị BIS.</div>`;
    return;
  }
  const { row, col } = state.selectedHex;
  const u = (state.draftComp.units || []).find((x) => x.row === row && x.col === col);
  const champNames = Object.keys(state.config?.champions || {}).sort();
  const recipeList = state.recipes.recipes || [];

  const champOpts = [`<option value="">-- Trống --</option>`]
    .concat(champNames.map((n) => `<option value="${escapeHtml(n)}" ${u?.champion === n ? "selected" : ""}>${escapeHtml(n)}</option>`))
    .join("");

  const itemSlotSelect = (idx) => {
    const cur = u?.items?.[idx] || "";
    const opts = [`<option value="">-- Đồ ${idx + 1} --</option>`]
      .concat(recipeList.map((r) => `<option value="${escapeHtml(r.id)}" ${cur === r.id ? "selected" : ""}>${escapeHtml(r.name_vi)}</option>`))
      .join("");
    return `<select id="hexItem${idx}">${opts}</select>`;
  };

  box.innerHTML = `
    <div class="card-title" style="margin-bottom:8px">Ô (${row}, ${col})</div>
    <div class="form-grid cols-4">
      <label><span>Tướng</span><select id="hexChamp">${champOpts}</select></label>
      <label><span>Số bản sao (1/3/9)</span><input type="number" id="hexCopies" min="1" max="9" value="${u?.copies || 3}" /></label>
      <label><span>Ưu tiên (1=Carry)</span><input type="number" id="hexPrio" min="1" max="3" value="${u?.priority || 1}" /></label>
      <div style="display:flex;align-items:flex-end;gap:6px">
        <button class="btn btn-primary btn-sm" onclick="applyHexEdit()">Cập Nhật Ô</button>
        <button class="btn btn-danger btn-sm" onclick="clearHexEdit()">Xóa Ô</button>
      </div>
    </div>
    <div class="form-grid" style="grid-template-columns:repeat(3,1fr);margin-top:8px">
      <label><span>Trang bị BIS 1</span>${itemSlotSelect(0)}</label>
      <label><span>Trang bị BIS 2</span>${itemSlotSelect(1)}</label>
      <label><span>Trang bị BIS 3</span>${itemSlotSelect(2)}</label>
    </div>
  `;
}

window.applyHexEdit = () => {
  if (!state.draftComp || !state.selectedHex) return;
  const { row, col } = state.selectedHex;
  const champ = document.getElementById("hexChamp").value;
  state.draftComp.units = (state.draftComp.units || []).filter((u) => !(u.row === row && u.col === col));
  if (champ) {
    const items = [0, 1, 2].map((i) => document.getElementById(`hexItem${i}`).value).filter(Boolean);
    state.draftComp.units.push({
      champion: champ,
      row,
      col,
      copies: Math.max(1, Math.min(9, parseInt(document.getElementById("hexCopies").value || "3", 10))),
      priority: Math.max(1, Math.min(3, parseInt(document.getElementById("hexPrio").value || "1", 10))),
      items,
    });
  }
  renderCompEditor();
};

window.clearHexEdit = () => {
  if (!state.draftComp || !state.selectedHex) return;
  const { row, col } = state.selectedHex;
  state.draftComp.units = (state.draftComp.units || []).filter((u) => !(u.row === row && u.col === col));
  renderCompEditor();
};

/* ---------- Tab 3: Tactics (Flip / Decoy / Scout) ---------- */
function renderTactics() {
  const cfg = state.config;
  if (!cfg) return;
  document.getElementById("selDragMode").value = cfg.timing?.drag_mode || "human";
  document.getElementById("chkDragVerify").checked = cfg.timing?.drag_verify !== false;

  const dc = cfg.decoy || {};
  document.getElementById("inpDecoySec").value = dc.finish_before ?? 2;
  document.getElementById("chkDecoyWatch").checked = !!dc.auto_watch;
  const pairs = dc.pairs || [];
  document.getElementById("decoyPairsList").innerHTML = pairs.length
    ? pairs
        .map(
          (p, i) =>
            `<span class="pair-tag">(${p[0][0]},${p[0][1]}) ⇄ (${p[1][0]},${p[1][1]}) <button class="btn btn-danger btn-xs" onclick="removeDecoyPair(${i})">×</button></span>`
        )
        .join("")
    : `<span class="muted small">Chưa có cặp ô Decoy nào.</span>`;

  document.getElementById("inpScoutDwell").value = cfg.scout?.dwell_sec ?? 0.24;
  renderScoutGallery();
}

window.removeDecoyPair = (idx) => {
  const pairs = [...(state.config.decoy?.pairs || [])];
  pairs.splice(idx, 1);
  state.config.decoy.pairs = pairs;
  renderTactics();
};

function renderScoutGallery() {
  const grid = document.getElementById("scoutGrid");
  const reps = state.scoutReports || [];
  if (!reps.length) {
    grid.innerHTML = `<div class="muted">Chưa có ảnh Scout. Bấm F7 trong game hoặc "Chạy Scout Ngay" để chụp 7 bàn cờ đối thủ.</div>`;
    return;
  }
  const bust = Date.now();
  grid.innerHTML = reps
    .map(
      (r) => `
    <div class="scout-card">
      ${r.image_file ? `<img src="/cache/scout/${encodeURIComponent(r.image_file)}?t=${bust}" alt="Nhà ${r.slot}" />` : ""}
      <div class="scout-card-meta">
        <span><strong>Nhà #${r.slot}</strong> · ${r.total_units} tướng (T:${r.left_units} / P:${r.right_units})</span>
        <span class="bias-badge">${escapeHtml(r.backline_bias)}</span>
      </div>
    </div>`
    )
    .join("");
}

/* ---------- Tab 4: Items & Recipes ---------- */
function renderRecipes() {
  const bar = document.getElementById("componentBar");
  const comps = state.recipes.components || [];
  bar.innerHTML = comps
    .map((c) => {
      const act = state.recipeCompFilter === c.id ? "active" : "";
      return `<button class="comp-btn ${act}" onclick="filterRecipesByComp('${escapeAttr(c.id)}')">
        <img src="${imgUrl(c.img)}" alt="" />
        <span>${escapeHtml(c.name_vi)}</span>
      </button>`;
    })
    .join("");

  const grid = document.getElementById("recipesGrid");
  const list = (state.recipes.recipes || []).filter(
    (r) => !state.recipeCompFilter || r.comp_a === state.recipeCompFilter || r.comp_b === state.recipeCompFilter
  );
  grid.innerHTML = list
    .map((r) => {
      const ca = itemById(r.comp_a);
      const cb = itemById(r.comp_b);
      return `
      <div class="recipe-card">
        <img class="main-it" src="${imgUrl(r.img)}" alt="" loading="lazy" />
        <div>
          <div style="font-weight:700">${escapeHtml(r.name_vi)}</div>
          <div class="recipe-sub">
            ${ca ? `<img src="${imgUrl(ca.img)}" title="${escapeHtml(ca.name_vi)}" />` : ""}
            <span>+</span>
            ${cb ? `<img src="${imgUrl(cb.img)}" title="${escapeHtml(cb.name_vi)}" />` : ""}
            <span class="muted" style="font-size:10.5px">${escapeHtml(ca?.name_vi || "")} + ${escapeHtml(cb?.name_vi || "")}</span>
          </div>
        </div>
      </div>`;
    })
    .join("");
}

window.filterRecipesByComp = (id) => {
  state.recipeCompFilter = state.recipeCompFilter === id ? null : id;
  renderRecipes();
};

function renderItemScanResult(data) {
  const detBox = document.getElementById("detectedItemsBox");
  const planBox = document.getElementById("craftPlanBox");
  const det = data.detected || [];
  const plan = data.plan || [];

  detBox.innerHTML = det.length
    ? det
        .map(
          (d) => `
      <div class="item-pill-row">
        <div class="item-pill-left">
          <img src="${imgUrl(d.img)}" alt="" />
          <div>
            <strong>${escapeHtml(d.name_vi)}</strong>
            <div class="muted" style="font-size:11px">Ô #${d.slot_index + 1} · ${d.is_component ? "Mảnh" : "Hoàn chỉnh"}</div>
          </div>
        </div>
        <span class="prog-badge">${Math.round(d.score * 100)}%</span>
      </div>`
        )
        .join("")
    : `<div class="muted">Không phát hiện trang bị nào trên cột bên trái (kiểm tra Calibrate vùng Items).</div>`;

  planBox.innerHTML = plan.length
    ? plan
        .map(
          (p) => `
      <div class="item-pill-row">
        <div>
          <strong>${escapeHtml(p.item_name)}</strong> → <span style="color:#f7dfaa">${escapeHtml(p.champion)}</span>
          <div class="muted" style="font-size:11px">Ô sân (${p.row}, ${p.col}) · Từ slot #${p.slot_indices.map((i) => i + 1).join(" + #")}</div>
        </div>
      </div>`
        )
        .join("")
    : `<div class="muted">Chưa có công thức nào khớp giữa cột đồ hiện tại và đội hình đang chọn.</div>`;
}

/* ---------- Tab 5: Library ---------- */
function renderLibrary() {
  const lib = state.library;
  if (!lib) return;
  document.getElementById("libMeta").textContent = `Set ${lib.set || "?"} · Patch ${lib.version || "?"} · ${lib.champions?.length || 0} tướng · ${lib.traits?.length || 0} tộc/hệ · ${lib.items?.length || 0} trang bị · ${lib.augments?.length || 0} lõi`;
  document.getElementById("patchBadge").textContent = `Set ${lib.set || "?"} · Patch ${lib.version || "local"}`;

  const grid = document.getElementById("libGrid");
  const q = state.libQuery.toLowerCase();
  const list = (lib[state.libTab] || []).filter((x) => {
    if (!q) return true;
    return (x.name || "").toLowerCase().includes(q) || (x.desc || "").toLowerCase().includes(q);
  });

  grid.innerHTML = list
    .slice(0, 200)
    .map((x) => {
      const sub =
        state.libTab === "champions"
          ? `${x.cost} vàng · ${(x.traits || []).join(", ")}`
          : state.libTab === "items"
          ? x.category || ""
          : x.desc || (x.champions ? x.champions.join(", ") : "");
      return `
      <div class="lib-card">
        ${x.img ? `<img src="${imgUrl(x.img)}" alt="" loading="lazy" />` : ""}
        <div>
          <div class="lib-card-name">${escapeHtml(x.name)}</div>
          <div class="lib-card-desc">${escapeHtml(sub)}</div>
        </div>
      </div>`;
    })
    .join("");
}

/* ---------- Tab 6: Calibration & Hotkeys ---------- */
function renderCalibAndHotkeys() {
  const cfg = state.config;
  if (!cfg) return;

  const monSel = document.getElementById("selMonitor");
  const mons = state.diagnostics?.monitors || [];
  monSel.innerHTML = `<option value="auto">Tự động (Màn chính)</option>` +
    mons.map((m) => `<option value="${m.index}">Màn #${m.index} (${m.width}×${m.height}${m.is_primary ? " · Chính" : ""})</option>`).join("");
  monSel.value = String(cfg.monitor ?? "auto");

  document.getElementById("selOverlayPos").value = cfg.overlay?.position || "top-left";
  document.getElementById("inpOverlayOpacity").value = cfg.overlay?.opacity ?? 0.88;
  document.getElementById("chkCompactOverlay").checked = !!cfg.overlay?.compact;
  document.getElementById("inpOcrThresh").value = cfg.ocr?.match_threshold ?? 78;
  document.getElementById("inpRollGap").value = cfg.timing?.roll_gap ?? 0.21;
  document.getElementById("inpAfterBuy").value = cfg.timing?.after_buy ?? 0.05;
  document.getElementById("chkFocus").checked = cfg.require_game_focus !== false;

  const keys = cfg.keys || {};
  document.querySelectorAll("#hotkeyGrid input[data-key]").forEach((inp) => {
    inp.value = keys[inp.dataset.key] || "";
  });
}

/* ---------- Tab 7: Logs & Diagnostics ---------- */
function renderDiagnostics() {
  const d = state.diagnostics;
  if (!d) return;
  const mon = d.active_monitor || {};
  const cards = [
    ["Capture Backend", (d.capture_backend || "?").toUpperCase()],
    ["OCR Backend", `${d.ocr_backend} (${d.ocr_version})`],
    ["Item Templates", `${d.item_templates_loaded} icon đã nạp`],
    ["Màn Hình Đang Chụp", `#${mon.index || 1} · ${mon.width || 0}×${mon.height || 0}`],
    ["Cửa Sổ Focus", d.foreground_window || "(trống)"],
    ["Chế Độ Dry-Run", d.dry_run ? "BẬT (Chỉ log)" : "TẮT (Gửi thật)"],
  ];
  document.getElementById("diagGrid").innerHTML = cards
    .map(([lbl, val]) => `<div class="diag-card"><div class="diag-label">${escapeHtml(lbl)}</div><div class="diag-val">${escapeHtml(val)}</div></div>`)
    .join("");
}

function renderLogs() {
  const logs = state.live?.logs || [];
  const levelFilter = document.getElementById("selLogLevel").value;
  const box = document.getElementById("logConsole");
  const filtered = levelFilter === "ALL" ? logs : logs.filter((l) => l.level === levelFilter);
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.innerHTML = filtered
    .map(
      (l) =>
        `<div class="log-line log-${l.level}"><span class="log-ts">[${l.time_str}] [${l.source}]</span>${escapeHtml(l.message)}</div>`
    )
    .join("");
  if (atBottom) box.scrollTop = box.scrollHeight;
}

/* ---------- Event Wiring ---------- */
function wireEvents() {
  // Topbar
  document.getElementById("chkDryRun").addEventListener("change", async (e) => {
    const res = await api("update_config", { patch: { dry_run: e.target.checked } });
    state.config = res.config;
    toast(e.target.checked ? "Đã bật Dry-Run (không gửi chuột/phím)" : "Đã tắt Dry-Run (chế độ chạy thật)");
  });

  document.getElementById("chkOverlayTop").addEventListener("change", async (e) => {
    const res = await api("update_config", { patch: { overlay: { enabled: e.target.checked } } });
    state.config = res.config;
  });

  document.getElementById("btnKill").addEventListener("click", async () => {
    await api("emergency_stop");
    toast("Đã dừng khẩn cấp toàn bộ module!");
  });

  // Roll Tab
  document.getElementById("btnToggleRoll").addEventListener("click", async () => {
    const res = await api("toggle_roll");
    toast(res.status || (res.running ? "Đã bật Auto Roll" : "Đã tắt Auto Roll"));
  });
  document.getElementById("btnAllIn").addEventListener("click", async () => {
    const res = await api("trigger_all_in");
    toast(res.status || "Đã kích hoạt All-In");
  });
  document.getElementById("btnTestShop").addEventListener("click", async () => {
    const res = await api("test_ocr");
    toast(`Đọc thử: Score ${res.score}/100 · Gold=${res.gold ?? "--"} · Lv=${res.level ?? "--"} · Khớp ${res.matched_slots}/5 ô`);
    await pollLive();
  });
  document.getElementById("btnResetMatch").addEventListener("click", async () => {
    await api("reset_match");
    toast("Đã đặt lại tiến độ ván mới.");
    await pollLive();
  });
  document.getElementById("btnClearTargets").addEventListener("click", async () => {
    const res = await api("set_targets", { targets: {} });
    state.config.targets = res.targets;
    renderTargets();
    renderChampionGrid();
  });

  const saveStrategyNow = async (silent = false) => {
    const g4 = parseInt(document.getElementById("inpGate4").value || "0", 10);
    const g5 = parseInt(document.getElementById("inpGate5").value || "0", 10);
    const roll_gate = {};
    if (g4 > 0) roll_gate["4"] = g4;
    if (g5 > 0) roll_gate["5"] = g5;
    const res = await api("update_config", {
      patch: {
        strategy: {
          econ: document.getElementById("selEcon").value,
          min_gold: parseInt(document.getElementById("inpMinGold").value || "0", 10),
          interest_cap: parseInt(document.getElementById("inpInterestCap").value || "50", 10),
          level_to: parseInt(document.getElementById("inpLevelTo").value || "0", 10),
          max_rolls: parseInt(document.getElementById("inpMaxRolls").value || "120", 10),
          roll_gate,
        },
      },
    });
    state.config = res.config;
    if (!silent) toast("Đã lưu chiến lược Roll.");
  };

  document.getElementById("btnSaveStrategy").addEventListener("click", () => saveStrategyNow(false));
  ["selEcon", "inpMinGold", "inpInterestCap", "inpLevelTo", "inpMaxRolls", "inpGate4", "inpGate5"].forEach((id) => {
    document.getElementById(id).addEventListener("change", () => saveStrategyNow(true));
  });

  document.getElementById("inpChampSearch").addEventListener("input", (e) => {
    state.champQuery = e.target.value;
    renderChampionGrid();
  });
  document.querySelectorAll("#costFilters .chip").forEach((c) => {
    c.addEventListener("click", () => {
      document.querySelectorAll("#costFilters .chip").forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      state.costFilter = c.dataset.cost;
      renderChampionGrid();
    });
  });

  // Comps Tab
  document.getElementById("btnNewComp").addEventListener("click", () => {
    state.selectedCompId = null;
    state.draftComp = {
      id: "",
      name: "Đội hình mới",
      playstyle: "fast8",
      target_level: 8,
      min_gold: 10,
      econ: "fixed",
      notes: "",
      units: [],
    };
    state.selectedHex = null;
    renderCompList();
    renderCompEditor();
  });

  document.getElementById("btnSaveComp").addEventListener("click", async () => {
    if (!state.draftComp) return;
    state.draftComp.name = document.getElementById("compName").value.trim() || "Đội hình mới";
    state.draftComp.playstyle = document.getElementById("compPlaystyle").value;
    state.draftComp.target_level = parseInt(document.getElementById("compLevel").value || "8", 10);
    state.draftComp.min_gold = parseInt(document.getElementById("compMinGold").value || "10", 10);
    state.draftComp.econ = state.draftComp.playstyle === "reroll" ? "slow_roll" : "fixed";
    state.draftComp.notes = document.getElementById("compNotes").value;
    const res = await api("save_comp", { comp_data: state.draftComp });
    state.comps = res.comps;
    selectComp(res.comp.id);
    toast(`Đã lưu đội hình "${res.comp.name}".`);
  });

  document.getElementById("btnDeleteComp").addEventListener("click", async () => {
    if (!state.selectedCompId) return;
    const res = await api("delete_comp", { comp_id: state.selectedCompId });
    state.comps = res.comps;
    if (state.comps.length) selectComp(state.comps[0].id);
    else {
      state.selectedCompId = null;
      state.draftComp = null;
      renderCompList();
    }
    toast("Đã xóa đội hình.");
  });

  document.getElementById("btnApplyComp").addEventListener("click", async () => {
    if (!state.selectedCompId) {
      toast("Hãy lưu hoặc chọn 1 đội hình trước.");
      return;
    }
    const res = await api("apply_comp", { comp_id: state.selectedCompId });
    if (res.ok) {
      state.config = res.config;
      renderStrategyForm();
      renderTargets();
      renderChampionGrid();
      renderCompList();
      toast(`Đã đồng bộ "${res.comp.name}" sang Auto Roll!`);
    }
  });

  document.getElementById("btnDeployComp").addEventListener("click", async () => {
    const res = await api("deploy_comp", { comp_id: state.selectedCompId || "" });
    toast(res.ok ? `Đã xếp ${res.deployed} tướng (${res.comp})` : res.reason || "Không xếp được");
  });

  document.getElementById("btnEquipComp").addEventListener("click", async () => {
    const res = await api("equip_items", { comp_id: state.selectedCompId || "" });
    toast(res.message || res.reason || "Xong");
  });

  // Tactics Tab
  document.getElementById("btnSaveFlipCfg").addEventListener("click", async () => {
    const res = await api("update_config", {
      patch: {
        timing: {
          drag_mode: document.getElementById("selDragMode").value,
          drag_verify: document.getElementById("chkDragVerify").checked,
        },
      },
    });
    state.config = res.config;
    toast("Đã lưu cấu hình đảo bài.");
  });
  document.getElementById("btnFlipBoard").addEventListener("click", async () => {
    const res = await api("flip_board", { force_all: false });
    toast(res.ok ? `Đảo bài: ${res.moved} lượt (${res.elapsed_ms || 0}ms)` : res.reason);
  });
  document.getElementById("btnFlipForce").addEventListener("click", async () => {
    const res = await api("flip_board", { force_all: true });
    toast(res.ok ? `Đảo toàn bộ: ${res.moved} lượt (${res.elapsed_ms || 0}ms)` : res.reason);
  });

  document.getElementById("btnAddDecoyPair").addEventListener("click", () => {
    const parseCoord = (s) => s.split(",").map((x) => parseInt(x.trim(), 10));
    const a = parseCoord(document.getElementById("inpPairA").value);
    const b = parseCoord(document.getElementById("inpPairB").value);
    if (a.length !== 2 || b.length !== 2 || a.some(Number.isNaN) || b.some(Number.isNaN)) {
      toast("Nhập đúng dạng row,col (ví dụ 3,0 và 3,6)");
      return;
    }
    state.config.decoy.pairs = [...(state.config.decoy.pairs || []), [a, b]];
    renderTactics();
  });

  document.getElementById("btnSaveDecoy").addEventListener("click", async () => {
    const res = await api("update_config", {
      patch: {
        decoy: {
          pairs: state.config.decoy.pairs || [],
          finish_before: parseInt(document.getElementById("inpDecoySec").value || "0", 10),
          auto_watch: document.getElementById("chkDecoyWatch").checked,
        },
      },
    });
    state.config = res.config;
    toast("Đã lưu cấu hình Decoy.");
  });
  document.getElementById("btnRunDecoy").addEventListener("click", async () => {
    const res = await api("execute_decoy");
    toast(res.ok ? `Đã đổi chỗ Decoy (${res.swaps} cặp)` : res.reason);
  });

  document.getElementById("btnSaveScout").addEventListener("click", async () => {
    const res = await api("update_config", {
      patch: { scout: { dwell_sec: parseFloat(document.getElementById("inpScoutDwell").value || "0.24") } },
    });
    state.config = res.config;
    toast("Đã lưu thời gian dừng Scout.");
  });
  document.getElementById("btnRunScout").addEventListener("click", async () => {
    toast("Đang chạy Scout 7 nhà...");
    const res = await api("run_scout");
    if (res.ok) {
      state.scoutReports = res.reports;
      renderScoutGallery();
      toast(`Scout xong ${res.reports.length} nhà!`);
    } else {
      toast(res.reason || "Scout thất bại");
    }
  });

  // Items Tab
  document.getElementById("btnScanItems").addEventListener("click", async () => {
    const res = await api("scan_items", { comp_id: state.selectedCompId || "" });
    renderItemScanResult(res);
    toast(`Quét thấy ${res.detected.length} trang bị, ${res.plan.length} món có thể ghép/lắp.`);
  });
  document.getElementById("btnEquipNow").addEventListener("click", async () => {
    const res = await api("equip_items", { comp_id: state.selectedCompId || "" });
    toast(res.message || res.reason || "Hoàn tất");
  });
  document.getElementById("btnResetRecipeFilter").addEventListener("click", () => {
    state.recipeCompFilter = null;
    renderRecipes();
  });

  // Library Tab
  document.querySelectorAll("#libSubTabs .chip").forEach((c) => {
    c.addEventListener("click", () => {
      document.querySelectorAll("#libSubTabs .chip").forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      state.libTab = c.dataset.lib;
      renderLibrary();
    });
  });
  document.getElementById("inpLibSearch").addEventListener("input", (e) => {
    state.libQuery = e.target.value;
    renderLibrary();
  });
  document.getElementById("btnSyncDDragon").addEventListener("click", async () => {
    toast("Đang đồng bộ dữ liệu mùa mới từ Riot Data Dragon...");
    try {
      const res = await api("sync_season_data", { lang: "vi_vn", download_icons: true });
      state.library = res.library;
      state.config = res.config;
      renderLibrary();
      renderChampionGrid();
      toast(`Đồng bộ thành công patch ${res.version}: ${res.champions} tướng, ${res.items} trang bị!`);
    } catch (err) {
      toast(`Lỗi đồng bộ: ${err.message}`);
    }
  });

  // Calibration Tab
  document.getElementById("btnOpenCalibrator").addEventListener("click", async () => {
    await api("open_visual_calibrator");
    toast("Đã mở cửa sổ Calibrator Trực Quan trên màn hình.");
  });
  document.getElementById("btnAutoCalib").addEventListener("click", async () => {
    const res = await api("auto_calibrate");
    const banner = document.getElementById("ocrTestBanner");
    banner.style.display = "block";
    banner.innerHTML = `<strong>Auto-Calibrate:</strong> Điểm ${res.score}/100 · Dịch ngang đề xuất: ${res.suggested_shift_x}px · Vàng=${res.gold ?? "--"} · Cấp=${res.level ?? "--"} · Khớp ${res.matched_slots}/5 ô shop.`;
    toast(`Auto-Calibrate xong (điểm ${res.score}/100)`);
  });
  document.getElementById("btnTestOcr").addEventListener("click", async () => {
    const res = await api("test_ocr");
    const banner = document.getElementById("ocrTestBanner");
    banner.style.display = "block";
    const names = (res.slots || []).map((s) => s.champion || s.raw_text || "-").join(" | ");
    banner.innerHTML = `<strong>Test OCR Live:</strong> Điểm ${res.score}/100 · Gold: <code>${res.gold ?? "--"}</code> · Lv: <code>${res.level ?? "--"}</code> · Stage: <code>${res.stage ?? "--"}</code> · Timer: <code>${res.timer ?? "--"}</code> · Shop: <code>${escapeHtml(names)}</code>`;
  });
  document.getElementById("btnResetCalib").addEventListener("click", async () => {
    const res = await api("reset_calibration");
    state.config = res.config;
    toast("Đã khôi phục toàn bộ tọa độ mặc định 1920×1080.");
  });

  document.getElementById("btnSaveGeneral").addEventListener("click", async () => {
    const monVal = document.getElementById("selMonitor").value;
    const res = await api("update_config", {
      patch: {
        monitor: monVal === "auto" ? "auto" : parseInt(monVal, 10),
        require_game_focus: document.getElementById("chkFocus").checked,
        overlay: {
          position: document.getElementById("selOverlayPos").value,
          opacity: parseFloat(document.getElementById("inpOverlayOpacity").value || "0.88"),
          compact: document.getElementById("chkCompactOverlay").checked,
        },
        ocr: {
          match_threshold: parseInt(document.getElementById("inpOcrThresh").value || "78", 10),
        },
        timing: {
          roll_gap: parseFloat(document.getElementById("inpRollGap").value || "0.21"),
          after_buy: parseFloat(document.getElementById("inpAfterBuy").value || "0.05"),
        },
      },
    });
    state.config = res.config;
    toast("Đã lưu cài đặt chung.");
  });

  document.getElementById("btnSaveHotkeys").addEventListener("click", async () => {
    const keys = {};
    document.querySelectorAll("#hotkeyGrid input[data-key]").forEach((inp) => {
      const v = inp.value.trim().toLowerCase();
      if (v) keys[inp.dataset.key] = v;
    });
    const res = await api("update_config", { patch: { keys } });
    state.config = res.config;
    renderStrategyForm();
    toast("Đã áp dụng bộ phím tắt mới!");
  });

  // Logs Tab
  document.getElementById("btnRefreshDiag").addEventListener("click", async () => {
    state.diagnostics = await api("get_diagnostics");
    renderDiagnostics();
  });
  document.getElementById("btnClearLogs").addEventListener("click", async () => {
    await api("clear_logs");
    await pollLive();
  });
  document.getElementById("selLogLevel").addEventListener("change", renderLogs);
}

async function pollLive() {
  try {
    state.live = await api("get_live_state");
    renderLive();
  } catch (_err) {}
}

async function init() {
  wireEvents();
  try {
    const boot = await api("get_bootstrap");
    state.config = boot.config;
    state.library = boot.library;
    state.recipes = boot.recipes;
    state.comps = boot.comps || [];
    state.diagnostics = boot.diagnostics;
    state.live = boot.live;
    state.scoutReports = boot.scout_reports || [];

    renderStrategyForm();
    renderChampionGrid();
    renderTargets();
    renderTactics();
    renderRecipes();
    renderLibrary();
    renderCalibAndHotkeys();
    renderDiagnostics();
    renderLive();

    if (state.comps.length) {
      const activeId = state.config?.strategy?.active_comp_id;
      const startId = state.comps.some((c) => c.id === activeId) ? activeId : state.comps[0].id;
      selectComp(startId);
    }

    setInterval(pollLive, 700);
  } catch (err) {
    toast(`Lỗi khởi động UI: ${err.message}`);
  }
}

init();
