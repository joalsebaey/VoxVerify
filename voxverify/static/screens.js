function RunDetail({ data: d, base, run, refresh, open, role, go, page, setPage }) {
  const [sample, choose] = useState(""),
    [sign, setSign] = useState(false);
  if (!d) return html`<div className="empty">Loading evaluation…</div>`;
  const s = d.summary;
  const rows = d.rows;
  const { offset = 0, limit = 60, total = rows.length } = d.page || {};
  function adjust(update) {
    choose("");
    setPage((previous) => ({ ...previous, offset: 0, ...update }));
  }
  const active = d.rows.find((r) => r.sample === sample);
  const terminal = ["COMPLETE", "PARTIAL", "FAILED", "CANCELLED"].includes(d.state);
  async function control(action) {
    await run(async () => {
      const x = await post(
        base + "/runs/" + d.id + "/" + action,
        {},
        { "Idempotency-Key": crypto.randomUUID() }
      );
      if (x.id) open(x.id);
      else await refresh();
    });
  }
  function decide(e) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    run(async () => {
      await post(base + "/decisions", {
        run_id: d.id,
        disposition: f.get("disposition"),
        reason: f.get("reason"),
        snapshot: d.snapshot_id,
      });
      setSign(false);
      await refresh();
    });
  }
  return html`<button className="quiet small" onClick=${() =>
    go("Evaluations")}>← Evaluations</button><${Heading} title=${d.plan.title} sub=${
    d.plan.model.name + " · " + d.plan.dataset_name + " · " + date(d.created)
  }><a className="button" href=${
    base + "/runs/" + d.id + "/export?profile=redacted"
  }>Redacted summary</a><a className="button primary" href=${
    base + "/runs/" + d.id + "/export"
  }>Download report</a></${Heading}>
 <div className="tabs"><${Tag} value=${d.state}/><${Tag} value=${d.policy}/>${
    !terminal && html`<button className="small" onClick=${() => control("cancel")}>Cancel run</button>`
  }${
    ["PARTIAL", "FAILED", "CANCELLED"].includes(d.state) &&
    html`<button className="small" onClick=${() => control("resume")}>Resume eligible cases</button>`
  }${
    role === "lead" &&
    terminal &&
    html`<button className="small" onClick=${() => setSign(!sign)}>Record decision</button>`
  }</div>
 <div className="cards"><${Metric} label="Cases completed" value=${
    s.succeeded + " / " + s.planned
  } feature/><${Metric} label=${d.plan.task === "stt" ? "Normalized WER" : "Generated seconds"} value=${
    d.plan.task === "stt" ? pct(s.normalized.wer) : s.output_seconds.toFixed(1)
  }/><${Metric} label=${d.plan.task === "stt" ? "Normalized CER" : "Completed reviews"} value=${
    d.plan.task === "stt" ? pct(s.normalized.cer) : d.reviews.complete
  }/><${Metric} label="Flagged cases" value=${s.flagged}/></div>
 ${d.reasons.length > 0 && html`<div className="notice">${d.reasons.map(tr).join(" · ")}</div>`}
 ${
   sign &&
   html`<form className="form panel padded formbox" onSubmit=${decide}><h2>Record lead decision</h2><label>Disposition<select name="disposition"><option value="hold">Hold</option><option value="approve">Approve and publish redacted summary</option><option value="reject">Reject</option></select></label><label>Decision rationale<textarea name="reason" required maxLength="800" /></label><button className="primary">Sign current evidence</button></form>`
 }
 ${
   d.decisions.length > 0 &&
   html`<${Panel} title="Recorded decisions"><${Table} heads=${[
     "Disposition",
     "Reason",
     "Signed",
   ]} rows=${d.decisions.map((x) => [pretty(x.disposition), x.reason, date(x.created)])}/></${Panel}>`
 }
 ${
   d.plan.task === "stt" &&
   html`<${Panel} title="Transcription measures" meta=${
     "Scoring profile · " + d.plan.scorer
   }><${Table} heads=${[
     "Scoring track",
     "Word errors / reference words",
     "WER",
     "Character errors / reference characters",
     "CER",
   ]} rows=${["raw", "normalized"].map((k) => [
     pretty(k),
     (s[k].word_errors || 0) + " / " + (s[k].words || 0),
     pct(s[k].wer),
     (s[k].char_errors || 0) + " / " + (s[k].chars || 0),
     pct(s[k].cer),
   ])}/><p className="padded">False transcripts on expected silence · ${s.false_speech_n} / ${
     s.no_speech_n
   } (${pct(s.false_speech_rate)})<br/>Protected span errors · ${s.critical_errors} incorrect · ${
     s.critical_unresolved
   } unresolved</p></${Panel}>`
 }
 <${MetricsDetail} d=${d}/><${ErrorTags} counts=${s.arabic_word_edits}/>
 <${Panel} title="Case evidence" meta=${
    d.plan.task === "stt"
      ? "Select a case to inspect the reference, prediction and edits."
      : "Select a case to play its output and inspect signal checks."
  } action=${html`<div className="actions"><input aria-label="Filter cases" className="filter" placeholder="Filter cases…" value=${
    page.q
  } onChange=${(e) =>
    adjust({
      q: e.target.value.slice(0, 200),
    })}/><label className="checkbox"><input type="checkbox" checked=${page.flagged} onChange=${(e) =>
    adjust({ flagged: e.target.checked })}/>Flagged</label></div>`}>
 <${Table} heads=${["Case", "Dialect", "Condition", "State", "Finding"]} rows=${rows.map((r) => [
    html`<button className="tlink" onClick=${() => choose(r.sample)}>${r.sample}</button>`,
    r.case.dialect || "Unknown",
    r.case.condition || "Unknown",
    html`<${Tag} value=${r.state}/>`,
    r.result.flags?.map(tr).join(" · ") || r.result.error || "—",
  ])} empty="No cases match this filter."/>
 ${
   total > limit &&
   html`<nav className="actions padded" aria-label="Case pages"><button disabled=${
     offset === 0
   } onClick=${() => adjust({ offset: Math.max(0, offset - limit) })}>Previous page</button><span>${
     offset + 1
   }–${Math.min(total, offset + limit)} / ${total}</span><button disabled=${
     offset + limit >= total
   } onClick=${() => adjust({ offset: offset + limit })}>Next page</button></nav>`
 }</${Panel}>
 ${
   active &&
   html`<${Panel} title=${active.sample} action=${html`<button className="quiet small" onClick=${() =>
     choose(
       ""
     )}>Close detail</button>`}><div className="padded"><div className="two"><div><small className="meta">Reference / prompt</small><p dir="auto" className="transcript">${
     active.case.reference_text || "(no speech)"
   }</p></div><div><small className="meta">Output</small>${
     active.result.audio_id
       ? html`<audio className="audio" controls src=${
           base + "/assets/" + active.result.audio_id + "/media"
         }/>`
       : html`<p dir="auto" className="transcript">${
           active.result.prediction ?? active.result.error ?? "—"
         }</p>`
   }</div></div>
 ${
   active.case.audio_path &&
   html`<label>Input audio<audio className="audio" controls src=${
     base + "/assets/" + active.case.audio_path + "/media"
   }/></label>`
 }
 ${
   active.result.normalized &&
   html`<h3>Word alignment</h3><div>${active.result.normalized.alignment.map(
     (t, i) =>
       html`<span key=${i} className=${t.op === "equal" ? "tag" : "edit"}><bdi dir="auto">${
         t.op === "equal" ? t.ref : (t.ref || "∅") + " → " + (t.hyp || "∅")
       }</bdi></span>`
   )}</div>`
 }
 <${CaseMethods} value=${active.result}/>
 ${active.result.signal && html`<pre>${JSON.stringify(active.result.signal, null, 2)}</pre>`}${
     active.result.critical?.length > 0 &&
     html`<h3>Protected spans</h3><${Table} heads=${[
       "Type",
       "Expected",
       "Observed",
       "Status",
     ]} rows=${active.result.critical.map((x) => [x.type, x.expected, x.observed || "∅", x.status])}/>`
   }
 ${
   active.result.verifier &&
   html`<p>Verifier WER ${pct(active.result.verifier.normalized.wer)} · Human control ${pct(
     active.result.human_control?.normalized.wer
   )}</p>`
 }</div></${Panel}>`
 }
 ${
   d.plan.task === "tts" &&
   html`<${Panel} title="Listener ratings"><div className="padded">${d.reviews.complete} of ${
     d.reviews.assigned
   } assigned reviews completed.<div className="drawer">${Object.entries(d.reviews.means).map(
     ([k, v]) =>
       html`<p key=${k}>${pretty(k)} · ${v == null ? tr("Awaiting ratings") : v.toFixed(2) + " / 5"}</p>`
   )}</div></div></${Panel}>`
 }`;
}
function Compare({ runs, base, run }) {
  const [result, set] = useState(null);
  function compare(e) {
    e.preventDefault();
    const o = Object.fromEntries(new FormData(e.currentTarget));
    run(async () => {
      if (o.baseline === o.candidate) throw Error("Choose two different evaluations.");
      set(await post(base + "/comparisons", o));
    });
  }
  let done = runs.filter((x) => ["COMPLETE", "PARTIAL"].includes(x.state));
  const opts = () =>
    done.map((r) => html`<option key=${r.id} value=${r.id}>${r.title} · ${r.id.slice(0, 6)}</option>`);
  return html`<${Heading} title="Compare evaluations" sub="Measure a candidate against a baseline on matched cases."/><section className="panel padded"><form className="form" onSubmit=${compare} onChange=${() =>
    set(
      null
    )}><div className="two"><label>Baseline<select name="baseline" required>${opts()}</select></label><label>Candidate<select name="candidate" defaultValue=${
    done[1]?.id
  } required>${opts()}</select></label></div><div><button className="primary" disabled=${
    done.length < 2
  }>Compare runs</button></div></form></section>${
    result &&
    html`<${PairedMetrics} result=${result}/><${PairedStatistics} r=${result}/><${Panel} title="Coverage"><div className="padded">Baseline ${
      result.baseline.succeeded
    }/${result.baseline.planned} · Candidate ${result.candidate.succeeded}/${
      result.candidate.planned
    }<p>Excluded from paired scoring: ${result.unmatched.join(", ") || "none"}</p></div></${Panel}>`
  }`;
}
function PairedMetrics({ result }) {
  const a = result.baseline_paired,
    b = result.candidate_paired;
  if (result.task === "tts") {
    const ar = a.tts || {},
      br = b.tts || {};
    const seconds = (n) => (n == null ? "—" : n.toFixed(2) + " s");
    return html`<${Panel} title="Matched synthesis results" meta=${
      result.paired + " successfully matched clips"
    }><${Table} heads=${["Metric", "Baseline", "Candidate"]} rows=${[
      ["Mean clip duration", seconds(ar.mean_duration_s), seconds(br.mean_duration_s)],
      ["Silent clips", ar.silent_clips ?? "—", br.silent_clips ?? "—"],
      ["Clipping flagged", ar.clipped_clips ?? "—", br.clipped_clips ?? "—"],
      ["Trailing silence flagged", ar.trailing_silence_clips ?? "—", br.trailing_silence_clips ?? "—"],
      ["Verifier WER", pct(ar.verifier?.wer), pct(br.verifier?.wer)],
      ["Human control WER", pct(ar.human_control?.wer), pct(br.human_control?.wer)],
    ]}/></${Panel}>`;
  }
  return html`<div className="cards"><${Metric} label="Matched successes" value=${
    result.paired
  } feature/><${Metric} label="Baseline WER" value=${pct(
    a.normalized.wer
  )}/><${Metric} label="Candidate WER" value=${pct(b.normalized.wer)}/><${Metric} label="WER change" value=${
    result.wer_delta == null ? "—" : (result.wer_delta * 100).toFixed(1) + " pp"
  }/></div>`;
}
function Listening({ base, role, runs, run }) {
  const [items, setItems] = useState([]),
    [members, setMembers] = useState([]),
    [item, setItem] = useState(null),
    [msg, setMsg] = useState("");
  const reload = useCallback(async () => {
    if (role === "reviewer") setItems(await api(base + "/assignments"));
    else if (role === "lead") setMembers(await api(base + "/members"));
  }, [base, role]);
  useEffect(() => {
    run(reload);
  }, [reload]);
  async function assign(e) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    await run(async () => {
      let res = await post(base + "/panels", {
        run_id: f.get("rid"),
        reviewer_id: f.get("uid"),
        limit: Number(f.get("limit")),
      });
      setMsg(res.assigned + " new clips assigned.");
    });
  }
  const open = (id) => run(async () => setItem(await api(base + "/assignments/" + id)));
  function rate(e) {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.currentTarget));
    Object.keys(f).forEach((k) => (f[k] = f[k] === "NA" ? null : Number(f[k])));
    run(async () => {
      await post(base + "/assignments/" + item.id + "/ratings", f);
      setItem(await api(base + "/assignments/" + item.id));
      await reload();
    });
  }
  const dim = (n) =>
    html`<label key=${n}>${pretty(
      n
    )}<select name=${n} required defaultValue=""><option value="" disabled>Choose a score</option>${[
      1, 2, 3, 4, 5,
    ].map(
      (v) => html`<option key=${v} value=${v}>${v}</option>`
    )}<option value="NA">Cannot judge</option></select></label>`;
  if (role === "lead")
    return html`<${Heading} title="Listening panels" sub="Assign a blind set of synthesized clips to a project reviewer."/>${
      msg && html`<div className="notice">${msg}</div>`
    }<section className="panel padded formbox"><form className="form" onSubmit=${assign}><label>TTS evaluation<select name="rid" required>${runs
      .filter((r) => r.task === "tts" && ["COMPLETE", "PARTIAL"].includes(r.state))
      .map(
        (r) => html`<option key=${r.id} value=${r.id}>${r.title}</option>`
      )}</select></label><label>Reviewer<select name="uid" required>${members
      .filter((m) => m.role === "reviewer")
      .map(
        (m) => html`<option key=${m.id} value=${m.id}>${m.username}</option>`
      )}</select></label><label>Maximum clips<input type="number" name="limit" min="1" max="100" defaultValue="10" required/></label><div><button className="primary">Assign clips</button></div></form></section>`;
  return html`<${Heading} title="Listening inbox" sub="Listen to the first pass before revealing the intended reading."/><div className="columns"><${Panel} title="Assigned clips"><${Table} heads=${[
    "Clip",
    "Phase",
  ]} empty="Your project lead has not assigned any clips." rows=${items.map((x, i) => [
    html`<button className="tlink" onClick=${() => open(x.id)}>Clip ${i + 1}</button>`,
    pretty(x.phase),
  ])}/></${Panel}>${
    item &&
    html`<section className="panel padded"><h2>Clip review</h2><p><${Tag} value=${
      item.phase
    }/></p><audio className="audio" key=${item.id} controls src=${
      item.media
    }/><p className="transcript" dir="auto">${item.reference_text}</p>${
      item.phase !== "DONE"
        ? html`<form className="form" key=${
            item.id + item.phase
          } onSubmit=${rate}><small className="meta">1 severe problem · 3 noticeable issue · 5 meets target</small>${(item.phase ===
          "FIRST"
            ? ["intelligibility"]
            : ["pronunciation", "naturalness", "dialect_fidelity"]
          ).map(dim)}<button className="primary">Submit ratings</button></form>`
        : html`<p>Review recorded.</p>`
    }</section>`
  }</div>`;
}
function Models({ models }) {
  return html`<${Heading} title="Model registry" sub="Operator-approved sources available to this installation."/><${Panel} title="Available sources"><${Table} heads=${[
    "Source",
    "Task",
    "Adapter",
    "Revision",
  ]} rows=${models.map((m) => [m.name, m.task.toUpperCase(), m.kind, m.revision])}/></${Panel}>`;
}
function Access({ base, run }) {
  const [members, set] = useState([]);
  const load = useCallback(async () => set(await api(base + "/members")), [base]);
  useEffect(() => {
    run(load);
  }, [load]);
  function save(e) {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.currentTarget));
    run(async () => {
      await post(base + "/members", f);
      await load();
    });
  }
  return html`<${Heading} title="Project access" sub="Manage roles for existing installation accounts."/><${Panel} title="Members"><${Table} heads=${[
    "Username",
    "Project role",
  ]} rows=${members.map((m) => [
    m.username,
    pretty(m.role),
  ])}/></${Panel}><form className="panel padded form formbox" onSubmit=${save}><h2>Assign a role</h2><label>Username<input name="username" required/></label><label>Role<select name="role">${[
    "reviewer",
    "tester",
    "lead",
    "viewer",
  ].map(
    (x) => html`<option key=${x}>${x}</option>`
  )}</select></label><div><button className="primary">Save access</button></div></form>`;
}
