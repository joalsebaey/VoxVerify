const numeric = (n) => (n == null ? "—" : Number(n).toFixed(3));
function bounds(x, percent = false) {
  if (!x || x.low == null) return x ? tr(x.reason) : "—";
  const fmt = percent ? pct : numeric;
  return fmt(x.low) + " … " + fmt(x.high);
}
function ProtocolFields({ task, models, options }) {
  const checks = models.filter((m) => m.task === "stt" && m.kind !== "transcript");
  return html`<fieldset className="rule-fields"><legend>Scoring protocol</legend>
    <label>Primary normalization profile<select name="primary" defaultValue="standard">${[
      "strict",
      "standard",
      "lenient",
    ].map((x) => html`<option key=${x} value=${x}>${pretty(x)}</option>`)}</select></label>
    <details><summary>${tr(
      "Customize normalization"
    )}</summary><label className="checkbox"><input type="checkbox" name="custom_profiles"/>${tr(
    "Use custom rules"
  )}</label>${Object.entries(options.normalization_defaults || {}).map(
    ([name, flags]) =>
      html`<fieldset className="rule-fields" key=${name}><legend>${pretty(name)}</legend>${Object.entries(
        flags
      ).map(
        ([k, on]) =>
          html`<label className="checkbox" key=${k}><input type="checkbox" name=${
            "norm_" + name + "_" + k
          } defaultChecked=${on}/>${tr(k)}</label>`
      )}</fieldset>`
  )}</details>
    <div className="two"><label>Confidence level<select name="confidence" defaultValue="0.95"><option value="0.90">90%</option><option value="0.95">95%</option><option value="0.99">99%</option></select></label>
    <label>Bootstrap replicates<input name="replicates" type="number" min="100" max="5000" defaultValue="1000"/></label></div>
    <div className="two"><label>Resampling unit<select name="unit" defaultValue="auto"><option value="auto">Automatic</option><option value="speaker">Speaker</option><option value="case">Case</option></select></label>
    <label>Random seed<input name="seed" type="number" min="0" max="4294967295" defaultValue="17"/></label></div>
    ${
      task === "tts" &&
      html`<label>Second ASR verifier<select name="verifier2"><option value="">Disabled</option>${checks.map(
        (m) => html`<option key=${m.id} value=${m.id}>${m.name}</option>`
      )}</select></label>`
    }
    <strong>Optional model-based metrics</strong>
    ${
      options.metrics.filter((x) => x.task === task).length
        ? options.metrics
            .filter((x) => x.task === task)
            .map(
              (m) =>
                html`<label key=${m.id} className="checkbox"><input type="checkbox" name="metric_ids" value=${
                  m.id
                } defaultChecked=${m.id === "dnsmos-p808"}/>${m.id} · ${pretty(m.family)}</label>`
            )
        : html`<small>No metric checkpoint registered for this task.</small>`
    }
    </fieldset>`;
}
function S3Import({ base, options, refresh, run }) {
  if (!options.s3_import) return null;
  async function load(e) {
    e.preventDefault();
    const form = e.currentTarget;
    const v = Object.fromEntries(new FormData(form));
    if (!v.version_id) delete v.version_id;
    await run(async () => {
      await post(base + "/imports/s3", v);
      form.reset();
      await refresh();
    });
  }
  return html`<form className="panel padded form formbox" onSubmit=${load}><h2>Import from S3</h2><label>Dataset name<input name="name" required/></label><label>Task<select name="task"><option value="stt">Speech to text</option><option value="tts">Text to speech</option></select></label><label>Object key inside project prefix<input name="key" required/></label><label>Object version (optional)<input name="version_id"/></label><button className="primary">Import object</button></form>`;
}
function MetricsDetail({ d }) {
  const s = d.summary,
    p = d.plan.protocol;
  if (!p) return null;
  const checks = Object.entries(s.verifiers || {}),
    dims = Object.entries(d.reviews.dimensions || {});
  const conf = s.confidence_intervals || {};
  const cohorts = Object.entries(d.groups).flatMap(([dimension, buckets]) =>
    Object.entries(buckets).map(([name, v]) => [
      pretty(dimension),
      name,
      v.planned,
      pct(v.normalized.wer),
      bounds(v.intervals?.wer, true),
      pct(v.normalized.cer),
      bounds(v.intervals?.cer, true),
    ])
  );
  const human =
    d.plan.task === "stt" ? { Adequacy: s.human_association || {} } : d.reviews.meta_evaluation || {};
  const associations = Object.entries(human).flatMap(([dim, ms]) =>
    Object.entries(ms).map(([k, v]) => [
      pretty(dim),
      k,
      v.n,
      numeric(v.spearman),
      numeric(v.pearson),
      tr(v.reason) || "—",
    ])
  );
  return html`${
    d.plan.task === "stt" &&
    html`<${Panel} title="Normalization and uncertainty" meta=${
      tr("Primary profile") + " · " + pretty(p.primary) + " · " + p.bootstrap.confidence * 100 + "%"
    }><${Table}
  heads=${["Profile", "Word errors / reference words", "WER", "WER interval", "CER", "CER interval", "Units"]}
  rows=${["raw", "strict", "standard", "lenient", "code_switch"]
    .filter((k) => s[k])
    .map((k) => [
      pretty(k),
      (s[k].word_errors || 0) + " / " + (s[k].words || 0),
      pct(s[k].wer),
      bounds(conf[k + "_wer"], true),
      pct(s[k].cer),
      bounds(conf[k + "_cer"], true),
      conf[k + "_wer"] ? conf[k + "_wer"].units + " · " + tr(conf[k + "_wer"].unit) : "—",
    ])}/></${Panel}>`
  }
  ${
    d.plan.task === "stt" &&
    cohorts.length > 0 &&
    html`<details className="panel padded"><summary>Cohort results</summary><${Table} heads=${[
      "Dimension",
      "Group",
      "Cases",
      "WER",
      "WER interval",
      "CER",
      "CER interval",
    ]} rows=${cohorts}/></details>`
  }
  ${
    Object.keys(p.metrics).length > 0 &&
    html`<${Panel} title="Automatic metrics"><${Table} heads=${[
      "Provider",
      "Family",
      "Mean",
      "Scored / planned",
      "Unavailable",
    ]} rows=${Object.entries(p.metrics).map(([k, m]) => {
      const v = s.metrics?.[k];
      return [
        k,
        pretty(m.family),
        numeric(v?.mean),
        (v?.scored || 0) + " / " + s.planned,
        Object.entries(v?.unavailable || {})
          .map(([r, n]) => tr(r) + " (" + n + ")")
          .join(", ") || "—",
      ];
    })}/></${Panel}>`
  }
  ${
    checks.length > 0 &&
    html`<${Panel} title="ASR verification"><${Table} heads=${[
      "Verifier",
      "Synthesized WER",
      "Human control WER",
      "Matched clips",
    ]} rows=${[...checks, [tr("Ensemble"), s.verifier_ensemble || {}]].map(([k, v]) => [
      k,
      pct(v.synthesized?.wer),
      pct(v.human_control?.wer),
      v.synthesized?.cases ?? 0,
    ])}/></${Panel}>`
  }
  ${
    dims.length > 0 &&
    html`<${Panel} title="Listening statistics"><${Table} heads=${[
      "Dimension",
      "MOS",
      "Interval",
      "Clips",
      "Ratings",
      "Weighted kappa",
    ]} rows=${dims.map(([k, v]) => [
      pretty(k),
      numeric(v.mos.estimate),
      bounds(v.mos),
      v.mos.cases,
      v.ratings,
      numeric(v.agreement.overlap_weighted_mean),
    ])}/><details className="padded"><summary>Reviewer pairs</summary><${Table} heads=${[
      "Dimension",
      "Reviewers",
      "Shared clips",
      "Quadratic kappa",
      "Reason",
    ]} rows=${dims.flatMap(([k, v]) =>
      v.agreement.pairs.map((x) => [
        pretty(k),
        x.reviewers.join(" / "),
        x.overlap,
        numeric(x.kappa),
        tr(x.reason) || "—",
      ])
    )}/></details></${Panel}>`
  }
  ${
    (dims.length > 0 || associations.length > 0) &&
    html`<${Panel} title="Automatic scores and human judgments"><${Table} heads=${[
      "Dimension",
      "Metric",
      "Matched clips",
      "Spearman",
      "Pearson",
      "Reason",
    ]} rows=${associations} empty="No matched human and automatic scores yet."/></${Panel}>`
  }`;
}
function CaseMethods({ value }) {
  const measures = Object.entries(value.metrics || {});
  const names = ["raw", "strict", "standard", "lenient", "code_switch"].filter((k) => value[k]);
  return html`${
    value.primary_profile &&
    html`<h3>Case scoring profiles</h3><${Table} heads=${[
      "Profile",
      "Word errors / reference words",
      "WER",
      "CER",
    ]} rows=${names.map((k) => [
      pretty(k),
      value[k].word_errors + " / " + value[k].words,
      pct(value[k].wer),
      pct(value[k].cer),
    ])}/>`
  }
  ${
    value.code_switch &&
    html`<h3>Code-switch equivalents</h3><p className="transcript" dir="auto">${value.code_switch.reference} → ${value.code_switch.hypothesis}</p>`
  }
  ${
    measures.length > 0 &&
    html`<${Table} heads=${["Provider", "Score", "Reason"]} rows=${measures.map(([k, v]) => [
      k,
      numeric(v.value),
      tr(v.reason) || "—",
    ])}/>`
  }
  ${
    Object.keys(value.verifiers || {}).length > 0 &&
    html`<${Table} heads=${[
      "Verifier",
      "Synthesized transcript",
      "Human control transcript",
    ]} rows=${Object.entries(value.verifiers).map(([k, v]) => [
      k,
      v.synthesized?.prediction ?? tr(v.synthesized?.reason) ?? "—",
      v.human_control?.prediction ?? tr(v.human_control?.reason) ?? "—",
    ])}/>`
  }`;
}
function PairedStatistics({ r }) {
  const intervals = Object.entries(r.paired_intervals || {}).filter(([k]) => !k.startsWith("normalized_"));
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(r, null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "voxverify-comparison.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return html`<${Panel} title="Paired comparison" action=${html`<button onClick=${download}>Download comparison</button>`}>
    ${
      intervals.length > 0 &&
      html`<${Table} heads=${[
        "Metric",
        "Candidate minus baseline",
        "Interval",
        "Matched clips",
        "Interpretation",
      ]} rows=${intervals.map(([k, x]) => [
        pretty(k),
        pct(x.estimate),
        bounds(x, true),
        x.cases,
        x.low == null
          ? tr(x.reason)
          : tr(x.high < 0 ? "Lower error" : x.low > 0 ? "Higher error" : "Includes zero"),
      ])}/>`
    }
    ${
      Object.keys(r.metric_pairs || {}).length > 0 &&
      html`<${Table} heads=${["Provider", "Baseline", "Candidate", "Shared clips"]} rows=${Object.entries(
        r.metric_pairs
      ).map(([k, v]) => [k, numeric(v.baseline), numeric(v.candidate), v.n])}/>`
    }
  </${Panel}>`;
}
