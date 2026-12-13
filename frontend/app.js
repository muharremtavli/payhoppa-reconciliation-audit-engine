"use strict";
// Canlı Lambda URL'sini buraya yazabilirsiniz (veya ?api=URL parametresi / giriş kutusu ile verin).
const DEFAULT_API_URL = "https://vi4vc5ddjpvftvwo7hr2yvzexy0itfma.lambda-url.eu-central-1.on.aws";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

const fmt = (v) => v === null || v === undefined ? "—" :
  "₺" + Number(v).toLocaleString("tr-TR", {minimumFractionDigits: 2, maximumFractionDigits: 2});

const SAMPLE = {
  internal_ledger: [
    {tx_id: "POS-1001", amount: "1250.00", currency: "TRY", status: "SETTLED"},
    {tx_id: "POS-1002", amount: "89.90", currency: "TRY", status: "SETTLED"},
    {tx_id: "POS-1003", amount: "3400.50", currency: "TRY", status: "SETTLED"},
    {tx_id: "POS-1004", amount: "212.35", currency: "TRY", status: "SETTLED"},
    {tx_id: "POS-1005", amount: "560.00", currency: "TRY", status: "SETTLED"},
    {tx_id: "POS-1006", amount: "75.25", currency: "TRY", status: "SETTLED"},
  ],
  bank_statement: [
    {tx_id: "POS-1001", amount: "1250.00", currency: "TRY", bank_ref: "BNK-77001"},
    {tx_id: "POS-1002", amount: "89.90", currency: "TRY", bank_ref: "BNK-77002"},
    {tx_id: "POS-1003", amount: "3400.00", currency: "TRY", bank_ref: "BNK-77003"},
    {tx_id: "POS-1005", amount: "560.00", currency: "TRY", bank_ref: "BNK-77005"},
    {tx_id: "POS-1006", amount: "75.25", currency: "TRY", bank_ref: "BNK-77006"},
    {tx_id: "BNK-ORPH-9", amount: "148.00", currency: "TRY", bank_ref: "BNK-77099"},
  ],
};

function apiBase() {
  return $("apiUrl").value.trim().replace(/\/+$/, '');
}

async function api(method, path, body) {
  const base = apiBase();
  if (!base) throw new Error("Önce ReconciliationApiUrl girin.");
  const res = await fetch(base + path, {
    method,
    headers: body ? {"Content-Type": "application/json"} : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function setMsg(text, isErr) {
  $("msg").className = isErr ? "err" : "";
  $("msg").textContent = text;
}

function loadSample() {
  $("ledger").value = JSON.stringify(SAMPLE.internal_ledger, null, 1);
  $("bank").value = JSON.stringify(SAMPLE.bank_statement, null, 1);
}

function renderResult(rep) {
  const s = rep.summary;
  const variance = Number(s.net_variance);
  $("kpis").innerHTML = [
    ["Toplam Defter Tutarı", fmt(s.total_internal), ""],
    ["Toplam Banka Tutarı", fmt(s.total_bank), ""],
    ["Net Sapma", fmt(s.net_variance), variance !== 0 ? "warn" : ""],
    ["Eşleşen İşlem", s.matched_count, ""],
    ["Uyuşmazlık", s.discrepancy_count, s.discrepancy_count ? "warn" : ""],
  ].map(([l, v, c]) => `<div class="kpi ${c}"><small>${l}</small><b>${esc(v)}</b></div>`).join("");

  const rows = rep.details.map((d) => `<tr class="r-${d.classification}">
    <td>${esc(d.tx_id)}</td><td><span class="tag ${d.classification}">${d.classification}</span></td>
    <td class="num">${fmt(d.internal_amount)}</td><td class="num">${fmt(d.bank_amount)}</td>
    <td class="num">${d.classification === "MATCHED" ? "—" : fmt(d.delta)}</td><td>${esc(d.bank_ref || "—")}</td></tr>`).join("");
  $("diff").innerHTML = `<p class="mono">Run: ${esc(rep.run_id)} · S3: ${esc(rep.report_key)}</p>
    <table><thead><tr><th>İşlem</th><th>Sınıf</th><th class="num">Defter</th><th class="num">Banka</th><th class="num">Fark</th><th>Banka Ref</th></tr></thead><tbody>${rows}</tbody></table>`;
}

async function run() {
  setMsg("Mutabakat çalışıyor…");
  try {
    const rep = await api("POST", "/reconcile", {
      settlement_date: $("date").value,
      internal_ledger: JSON.parse($("ledger").value),
      bank_statement: JSON.parse($("bank").value),
    });
    renderResult(rep);
    setMsg("Mutabakat tamamlandı.");
    await verify();
    await listRuns();
  } catch (e) {
    setMsg(e.message, true);
  }
}

async function verify() {
  const box = $("chain");
  try {
    const v = await api("GET", "/audit/verify");
    box.className = "chain " + (v.valid ? "ok" : "bad");
    box.innerHTML = (v.valid ? "✔ ZİNCİR DOĞRULANDI" : "✖ ZİNCİR BOZULMUŞ — kayıt #" + esc(v.broken_at)) +
      `<div>Kontrol edilen kayıt: ${esc(v.checked_records)}</div>
       <div class="mono">Zincir başı hash: ${esc(v.chain_head_hash)}</div>`;
  } catch (e) {
    box.className = "chain bad";
    box.textContent = e.message;
  }
}

async function listRuns() {
  try {
    const r = await api("GET", "/runs");
    $("runs").innerHTML = r.runs.length ? `<table><thead><tr><th>Tarih</th><th>Çalıştırma</th><th class="num">Eşleşen</th><th class="num">Uyuşmazlık</th><th class="num">Net Sapma</th></tr></thead><tbody>` +
      r.runs.map((x) => `<tr><td>${esc(x.settlement_date)}</td><td class="mono">${esc(x.run_id)}</td>
      <td class="num">${esc(x.summary.matched_count)}</td><td class="num">${esc(x.summary.discrepancy_count)}</td>
      <td class="num">${fmt(x.summary.net_variance)}</td></tr>`).join("") + "</tbody></table>" : "<em>Kayıt yok.</em>";
  } catch (e) {
    setMsg(e.message, true);
  }
}

window.addEventListener("DOMContentLoaded", () => {
  const q = new URLSearchParams(location.search).get("api");
  $("apiUrl").value = q || localStorage.getItem("payhoppa_api") || DEFAULT_API_URL;
  $("date").value = new Date().toISOString().slice(0, 10);
  loadSample();
  $("saveUrl").onclick = () => { localStorage.setItem("payhoppa_api", apiBase()); setMsg("URL kaydedildi."); };
  $("loadSample").onclick = loadSample;
  $("runSample").onclick = () => { loadSample(); run(); };
  $("runBtn").onclick = run;
  $("verifyBtn").onclick = verify;
  $("runsBtn").onclick = listRuns;
});
