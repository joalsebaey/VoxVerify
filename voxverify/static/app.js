"use strict";
const { useState, useEffect, useCallback } = React,
  html = localizedHtml;
const paths = {
  Playground:"M8 4v16l12-8z",
  "Dataset editor":"M3 4h18v16H3z M3 10h18 M9 4v16",
  "Blind listening":"M4 14v-3a8 8 0 0 1 16 0v3 M4 14h4v5H4z M16 14h4v5h-4z",
  Overview: "M3 10l9-7 9 7v11h-6v-7H9v7H3z",
  Datasets: "M4 6c0-4 16-4 16 0s-16 4-16 0m0 0v12c0 4 16 4 16 0V6M4 12c0 4 16 4 16 0",
  Evaluations: "M4 19V5m0 14h16M8 16v-5m5 5V8m5 8V4",
  Compare: "M4 7h15m-4-4 4 4-4 4M20 17H5m4-4-4 4 4 4",
  Listening: "M4 15v-3a8 8 0 0 1 16 0v3M4 13h4v8H4zM16 13h4v8h-4z",
  Models: "M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10",
  Access: "M4 20v-2a5 5 0 0 1 10 0v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8m7 1a4 4 0 0 1 4 4v4",
  Published: "M5 4h14v16H5zM9 9h6m-6 4h6",
};
let csrf = "";
const api = async (url, options = {}) => {
  const method = options.method || "GET",
    headers = { ...(options.headers || {}) };
  if (method !== "GET") headers["X-CSRF-Token"] = csrf;
  let body = options.body;
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const res = await fetch(url, { ...options, method, body, headers, credentials: "same-origin" });
  let data;
  try {
    data = await res.json();
  } catch {
    throw Error("The service did not return a readable response.");
  }
  if (!res.ok) {
    if (res.status === 401 && url != "/api/auth/login" && url != "/api/auth/me")
      window.dispatchEvent(new Event("vx-expired"));
    let d = data.detail;
    throw Error(Array.isArray(d) ? d.map((x) => x.msg).join(", ") : d || "Request failed");
  }
  return data;
};
const post = (url, body, headers) => api(url, { method: "POST", body, headers });
const pct = (n) => (n == null ? "—" : (n * 100).toFixed(1) + "%");
const date = (t) =>
  new Date(t * 1000).toLocaleString(currentLanguage() === "ar" ? "ar-EG" : undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
const pretty = (s) =>
  tr(
    s
      .toLowerCase()
      .replaceAll("_", " ")
      .replace(/^./, (x) => x.toUpperCase())
  );
function Logo() {
  return html`<div className="logo"><img src="/static/icon.svg" alt=""/>VoxVerify</div>`;
}
function Icon({ name }) {
  return html`<span className="navicon" aria-hidden="true"><svg viewBox="0 0 24 24"><path d=${paths[name]} /></svg></span>`;
}
function Tag({ value }) {
  const type = ["COMPLETE", "SUCCEEDED", "PASS", "DONE", "APPROVE"].includes(value)
    ? "good"
    : ["FAILED", "FAIL", "REJECT", "UNKNOWN_REMOTE"].includes(value)
    ? "bad"
    : ["PARTIAL", "RUNNING", "QUEUED", "INCONCLUSIVE", "HOLD", "CANCELLING"].includes(value)
    ? "warn"
    : "";
  return html`<span className=${"tag " + type}><i className="dot"></i>${pretty(value)}</span>`;
}
function Heading({ title, sub, children }) {
  return html`<header className="heading"><div><h1>${title}</h1><p>${tr(
    sub
  )}</p></div><div className="actions">${children}</div></header>`;
}
function Panel({ title, meta, action, children }) {
  return html`<section className="panel"><div className="card-head"><div><h2>${title}</h2>${
    meta && html`<p className="meta">${tr(meta)}</p>`
  }</div>${action}</div>${children}</section>`;
}
function Metric({ label, value, feature }) {
  return html`<div className=${"metric " + (feature ? "feature" : "")}><span>${tr(
    label
  )}</span><strong>${value}</strong></div>`;
}
function Table({ heads, rows, empty }) {
  return rows.length
    ? html`<div className="tablewrap"><table><thead><tr>${heads.map(
        (h) => html`<th scope="col" key=${h}>${tr(h)}</th>`
      )}</tr></thead><tbody>${rows.map(
        (r, i) => html`<tr key=${i}>${r.map((cell, j) => html`<td key=${j}>${cell}</td>`)}</tr>`
      )}</tbody></table></div>`
    : html`<div className="empty">${tr(empty || "No items yet.")}</div>`;
}
function Login({ ready }) {
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [sso, setSSO] = useState(false);
  useEffect(() => {
    api("/api/auth/options")
      .then((x) => setSSO(x.oidc))
      .catch(() => {});
  }, []);
  async function enter(e) {
    e.preventDefault();
    const v = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    try {
      await post("/api/auth/login", Object.fromEntries(v));
      await ready();
    } catch (x) {
      setError(x.message);
    } finally {
      setBusy(false);
    }
  }
  return html`<main className="login"><section className="brandpanel"><${Logo}/><div><h1>Speech evaluation workspace</h1><p>Evaluate speech recognition and synthesis, inspect Arabic transcripts, and review model output together.</p></div><div className="signal" aria-hidden="true">${Array.from(
    { length: 54 },
    (_, i) =>
      html`<i key=${i} style=${{
        height: 8 + Math.abs(Math.sin(i * 0.34) * Math.cos(i * 0.19)) * 90 + "%",
      }}></i>`
  )}</div></section><section className="loginbody"><${LanguageToggle}/><h2>Sign in</h2><p>Use your workspace account.</p>${
    error && html`<div className="alert" role="alert">${tr(error)}</div>`
  }<form className="form" onSubmit=${enter}><label>Username<input name="username" autoComplete="username" required autoFocus /></label><label>Password<input name="password" type="password" autoComplete="current-password" required /></label><button className="primary" disabled=${busy}>${tr(
    busy ? "Signing in…" : "Sign in to workspace"
  )}</button></form>${
    sso && html`<p><a className="button" href="/api/auth/oidc/start">Sign in with organization SSO</a></p>`
  }</section></main>`;
}
function RunList({ runs, open }) {
  return html`<${Table} heads=${[
    "Evaluation",
    "Task",
    "Execution",
    "Cases",
  ]} empty="Create an evaluation to start collecting results." rows=${runs.map((r) => [
    html`<button className="tlink" onClick=${() => open(r.id)}>${r.title}</button><small className="sub">${
      r.model
    } · ${date(r.created)}</small>`,
    r.task.toUpperCase(),
    html`<${Tag} value=${r.state}/>`,
    r.planned,
  ])}/>`;
}
function Overview({ runs, sets, detail, open, go }) {
  const s = detail?.summary,
    groups = detail?.groups?.dialect || {};
  return html`<${Heading} title="Evaluation overview" sub="Speech recognition and synthesis across this project."><button className="primary" onClick=${() =>
    go("New evaluation")}>＋ New evaluation</button></${Heading}>
 <div className="cards"><${Metric} label="Evaluation runs" value=${
    runs.length
  } feature/><${Metric} label="Dataset versions" value=${
    sets.length
  }/><${Metric} label="Cases in focus run" value=${
    s?.planned ?? "—"
  }/><${Metric} label="Flagged in focus run" value=${s?.flagged ?? "—"}/></div>
 <div className="columns"><div><${Panel} title="Recent evaluations" action=${html`<button className="quiet small" onClick=${() =>
    go("Evaluations")}>View all →</button>`}><${RunList} runs=${runs.slice(
    0,
    6
  )} open=${open}/></${Panel}></div><div><${Panel} title="Error rate by dialect" meta=${
    detail ? detail.plan.title + " · normalized WER" : "Select a scored STT run"
  }><div className="padded">${
    Object.entries(groups).length
      ? Object.entries(groups).map(
          ([k, v]) =>
            html`<div className="barrow" key=${k}><div className="row"><b>${k}</b><span>${pct(
              v.normalized.wer
            )}</span></div><div className="track"><div className="fill" style=${{
              width: Math.min(100, 100 * (v.normalized.wer || 0)) + "%",
            }}></div></div><small className="meta">${v.planned} cases · ${
              v.normalized.words || 0
            } reference words</small></div>`
        )
      : "No scored STT cases yet."
  }</div></${Panel}></div></div>
 ${
   detail &&
   html`<${Panel} title="Cases to inspect" meta=${
     detail.plan.title
   } action=${html`<button className="quiet small" onClick=${() =>
     open(detail.id)}>Open evaluation →</button>`}><${Table} heads=${[
     "Case",
     "Reference",
     "Finding",
   ]} empty="No cases flagged in the focus run." rows=${detail.rows
     .filter((r) => r.result.flags?.length)
     .slice(0, 4)
     .map((r) => [
       r.sample,
       html`<bdi dir="auto">${r.case.reference_text || "Non-speech"}</bdi>`,
       r.result.flags.map(tr).join(" · "),
     ])}/></${Panel}>`
 }`;
}
function Datasets({ sets, base, refresh, run, go, options }) {
  const [show, setShow] = useState(false);
  function upload(e) {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    run(async () => {
      await post(base + "/datasets", data);
      setShow(false);
      await refresh();
    });
  }
  return html`<${Heading} title="Datasets" sub="Immutable case sets, reference transcripts and audio assets."><button className="primary" onClick=${() =>
    setShow(!show)}>${tr(show ? "Close import" : "＋ Import dataset")}</button></${Heading}>
 ${
   show &&
   html`<section className="panel padded formbox"><form className="form" onSubmit=${upload}><h2>Import dataset</h2><label>Dataset name<input name="name" required maxLength="100"/></label><label>Task<select name="task"><option value="stt">Speech to text</option><option value="tts">Text to speech</option></select></label><label>Manifest or audio bundle<input type="file" name="file" accept=".zip,.csv,.jsonl" required/></label><small className="meta">Use a UTF-8 CSV/JSONL file or a ZIP with a root manifest and relative WAV/FLAC paths.</small><div className="actions"><button className="primary">Import version</button><a href=${
     base + "/examples/stt"
   }>STT example</a><a href=${base + "/examples/profile-checks"}>${tr(
     "Arabic scoring examples"
   )}</a><a href=${base + "/examples/arabic-tts"}>Arabic TTS prompts</a></div></form></section>`
 }
 ${show && html`<${S3Import} ...${{ options, base, run, refresh }}/>`}
 <${Panel} title="Dataset versions"><${Table} heads=${[
    "Name",
    "Task",
    "Cases",
    "Fingerprint",
    "Imported",
  ]} empty="Import a dataset to run your first evaluation." rows=${sets.map((x) => [
    x.name,
    x.task.toUpperCase(),
    x.total,
    x.fingerprint.slice(0, 10),
    date(x.created),
  ])}/></${Panel}>`;
}
function NewRun({ sets, models, base, role, run, open, refresh, options }) {
  const [ds, setDs] = useState(sets[0]?.id || ""),
    [model, setModel] = useState(""),
    [plan, setPlan] = useState(null),
    [gate, setGate] = useState(false),
    [key, setKey] = useState("");
  const selected = sets.find((x) => x.id === ds);
  const compatible = models.filter((x) => x.task === selected?.task);
  async function check(e) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const p = {
      dataset: ds,
      model_id: f.get("model"),
      title: f.get("title"),
      verifier: f.get("verifier") || null,
      verifier2: f.get("verifier2") || null,
      primary: f.get("primary") || "standard",
      bootstrap: {
        confidence: Number(f.get("confidence") || 0.95),
        replicates: Number(f.get("replicates") || 1000),
        seed: Number(f.get("seed") ?? 17),
        unit: f.get("unit") || "auto",
      },
      metric_ids: f.getAll("metric_ids"),
    };
    if (f.has("custom_profiles")) {
      p.normalization = Object.fromEntries(
        Object.entries(options.normalization_defaults).map(([name, flags]) => [
          name,
          Object.fromEntries(Object.keys(flags).map((k) => [k, f.has("norm_" + name + "_" + k)])),
        ])
      );
    }
    if (gate) {
      p.policy = {};
      if (f.get("bound")) p.policy.max_wer = Number(f.get("bound"));
      if (f.get("critical")) p.policy.block_critical = true;
      if (f.get("raters")) p.policy.min_raters = Number(f.get("raters"));
      if (f.get("coverage")) p.policy.min_per_dialect = Number(f.get("coverage"));
      if (!Object.keys(p.policy).length) {
        await run(async () => {
          throw Error("Choose at least one release rule.");
        });
        return;
      }
    }
    await run(async () => {
      setPlan(await post(base + "/plans", p));
      setKey(crypto.randomUUID());
    });
  }
  async function start() {
    await run(async () => {
      const out = await post(
        base + "/runs",
        { plan_id: plan.id, plan_hash: plan.hash },
        { "Idempotency-Key": key }
      );
      await refresh();
      open(out.id);
    });
  }
  return html`<${Heading} title="New evaluation" sub="Freeze the dataset, model revision and scoring settings before execution."/>
 <div className="columns"><section className="panel padded"><form className="form" onSubmit=${check} onChange=${() =>
    setPlan(
      null
    )}><label>Evaluation name<input name="title" placeholder="Optional run name" maxLength="120"/></label><label>Dataset version<select value=${ds} onChange=${(
    e
  ) => {
    setDs(e.target.value);
    setModel("");
    setGate(false);
  }}>${sets.map(
    (x) => html`<option key=${x.id} value=${x.id}>${x.name} · ${x.task.toUpperCase()}</option>`
  )}</select></label><label>Model or output source<select name="model" value=${
    model || compatible[0]?.id || ""
  } onChange=${(e) => setModel(e.target.value)}>${compatible.map(
    (m) => html`<option key=${m.id} value=${m.id}>${m.name}</option>`
  )}</select></label>
 ${
   selected?.task === "tts" &&
   html`<label>Transcription verifier<select name="verifier"><option value="">Signal checks only</option>${models
     .filter((m) => m.task === "stt" && m.kind !== "transcript")
     .map((m) => html`<option key=${m.id} value=${m.id}>${m.name}</option>`)}</select></label>`
 }
 ${
   role === "lead" &&
   html`<label className="checkbox"><input type="checkbox" checked=${gate} onChange=${(e) =>
     setGate(e.target.checked)}/>Approve a release rule for this run</label>`
 }
 ${
   gate &&
   html`<fieldset className="rule-fields"><legend>Release rules</legend>${
     selected?.task === "stt"
       ? html`<label>Maximum normalized WER (fraction)<input name="bound" type="number" min="0" max="10" step="0.001" placeholder="Optional ceiling"/></label><label className="checkbox"><input name="critical" type="checkbox"/>Block incorrect protected spans</label>`
       : html`<label>Minimum fully rated listeners per clip<input type="number" name="raters" min="1" max="100" placeholder="Optional minimum"/></label>`
   }${
     !!selected?.required_dialects?.length &&
     html`<label>Minimum cases per required dialect<input name="coverage" type="number" min="1" max="100" placeholder="Optional minimum"/></label><small>${selected.required_dialects.join(
       ", "
     )}</small>`
   }</fieldset>`
 }
 <${ProtocolFields} task=${selected?.task} models=${models} options=${options}/>
 <div><button className="primary" disabled=${!ds}>Validate plan</button></div></form></section>
 <${Panel} title="Preflight">${
    plan
      ? html`<div className="padded"><span className="tag good">Ready to queue</span><h3 style=${{
          marginTop: 15,
        }}>${plan.title}</h3><p>${plan.planned} cases · ${
          plan.model.name
        }</p><p className="meta">Dataset ${plan.dataset_hash.slice(0, 12)} · ${
          plan.scorer
        }</p><p className="meta">${tr(plan.remote ? "Approved remote inference" : "Local execution")} · ${tr(
          Object.keys(plan.policy).length ? "Approved policy" : "Measurements only"
        )}</p><button className="primary" onClick=${start}>Queue evaluation</button></div>`
      : html`<div className="empty">Validate the plan to see its case count, scoring revision and execution destination.</div>`
  }</${Panel}></div>`;
}
