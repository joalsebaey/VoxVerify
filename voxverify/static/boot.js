function App() {
  const [user, setUser] = useState(undefined),
    [project, setProject] = useState(""),
    [view, setView] = useState("Overview"),
    [err, setErr] = useState(""),
    [sets, setSets] = useState([]),
    [runs, setRuns] = useState([]),
    [models, setModels] = useState([]),
    [focus, setFocus] = useState(null),
    [selected, setSelected] = useState(""),
    [detail, setDetail] = useState(null),
    [pub, setPub] = useState([]),
    [busy, setBusy] = useState(false);
  const [casePage, setCasePage] = useState({ offset: 0, q: "", flagged: false });
  const [options, setOptions] = useState({ metrics: [], s3_import: false });
  const [, setLanguage] = useState(currentLanguage());
  useEffect(() => {
    const update = () => setLanguage(currentLanguage());
    window.addEventListener("vx-language", update);
    return () => window.removeEventListener("vx-language", update);
  }, []);
  const alive = React.useRef(0);
  const pageRef = React.useRef(0);
  const ready = useCallback(async () => {
    try {
      const me = await api("/api/auth/me");
      csrf = me.csrf;
      setUser(me);
      const saved = sessionStorage.getItem("vx-project");
      const p = me.projects.find((x) => x.id === saved) || me.projects[0];
      setProject(p?.id || "");
      const linked = location.hash.match(/^#run\/([\w-]+)$/);
      if (linked && p && ["lead", "tester"].includes(p.role)) {
        setSelected(linked[1]);
        setView("Run detail");
      } else setView(p?.role === "reviewer" ? "Listening" : p?.role === "viewer" ? "Published" : "Playground");
    } catch (e) {
      setUser(null);
    }
  }, []);
  useEffect(() => {
    ready();
    const expire = () => {
      alive.current++;
      pageRef.current++;
      setUser(null);
      setProject("");
      setRuns([]);
      setSets([]);
      setModels([]);
      setFocus(null);
      setDetail(null);
      setSelected("");
      setPub([]);
      csrf = "";
      setErr("");
    };
    window.addEventListener("vx-expired", expire);
    return () => window.removeEventListener("vx-expired", expire);
  }, [ready]);
  const role = user?.projects?.find((x) => x.id === project)?.role,
    base = "/api/v1/projects/" + encodeURIComponent(project);
  const act = useCallback(async (fn) => {
    setErr("");
    try {
      return await fn();
    } catch (e) {
      setErr(e.message);
    }
  }, []);
  const refresh = useCallback(async () => {
    if (!project || !role) return;
    let seq = ++alive.current;
    if (role === "viewer") {
      const pp = await api(base + "/publications");
      if (seq === alive.current) setPub(pp);
      return;
    }
    if (!["lead", "tester"].includes(role)) return;
    const [rs, ds, ms, ops] = await Promise.all([
      api(base + "/runs"),
      api(base + "/datasets"),
      api(base + "/models"),
      api(base + "/options"),
    ]);
    if (seq !== alive.current) return;
    setRuns(rs);
    setSets(ds);
    setModels(ms);
    setOptions(ops);
    const rf =
      rs.find((x) => x.task === "stt" && x.state === "COMPLETE" && x.model === "Uploaded transcripts") ||
      rs.find((x) => x.task === "stt" && x.state === "COMPLETE");
    const f = rf ? await api(base + "/runs/" + rf.id + "?limit=4&flagged=true") : null;
    if (seq === alive.current) setFocus(f);
  }, [base, project, role]);
  useEffect(() => {
    act(refresh);
    return () => {
      alive.current++;
    };
  }, [refresh]);
  const refreshDetail = useCallback(async () => {
    if (!selected || view !== "Run detail") return;
    const n = ++pageRef.current;
    const query =
      "?limit=60&offset=" +
      casePage.offset +
      "&flagged=" +
      casePage.flagged +
      "&q=" +
      encodeURIComponent(casePage.q);
    const d = await api(base + "/runs/" + selected + query);
    if (n === pageRef.current) setDetail(d);
  }, [view, base, selected, casePage]);
  useEffect(() => {
    act(refreshDetail);
    return () => {
      pageRef.current++;
    };
  }, [refreshDetail]);
  useEffect(() => {
    const running = runs.some((r) => ["RUNNING", "QUEUED", "CANCELLING"].includes(r.state));
    if (!running && !["RUNNING", "QUEUED", "CANCELLING"].includes(detail?.state)) return;
    const t = setInterval(() => {
      act(refresh);
      act(refreshDetail);
    }, 1500);
    return () => clearInterval(t);
  }, [runs, detail?.state, refresh, refreshDetail, act]);
  function go(v) {
    setErr("");
    setView(v);
    setDetail(null);
    setSelected("");
    history.replaceState(null, "", location.pathname);
    window.scrollTo(0, 0);
  }
  function open(id) {
    setCasePage({ offset: 0, q: "", flagged: false });
    setErr("");
    setSelected(id);
    setDetail(null);
    setView("Run detail");
    history.replaceState(null, "", "#run/" + id);
    window.scrollTo(0, 0);
  }
  function change(p) {
    alive.current++;
    pageRef.current++;
    setProject(p);
    sessionStorage.setItem("vx-project", p);
    setRuns([]);
    setSets([]);
    setModels([]);
    setFocus(null);
    setPub([]);
    const ro = user.projects.find((x) => x.id === p).role;
    go(ro === "reviewer" ? "Listening" : ro === "viewer" ? "Published" : "Playground");
  }
  async function exit() {
    await act(async () => {
      await post("/api/auth/logout", {});
      alive.current++;
      pageRef.current++;
      setUser(null);
      setProject("");
      setRuns([]);
      setSets([]);
      setModels([]);
      setFocus(null);
      setDetail(null);
      setSelected("");
      setPub([]);
      csrf = "";
      history.replaceState(null, "", location.pathname);
    });
  }
  if (user === undefined) return html`<div className="empty">Opening VoxVerify…</div>`;
  if (!user) return html`<${Login} ready=${ready}/>`;
  let nav =
    role === "reviewer"
      ? ["Listening","Blind listening"]
      : role === "viewer"
      ? ["Published"]
      : [
          "Playground",
          "Overview",
          "Datasets",
          "Evaluations",
          "Compare",
          "Models","Dataset editor","Blind listening",
          ...(role === "lead" ? ["Listening", "Access"] : []),
        ];
  const common = { base, role, run: act, refresh, open, go, options };
  let content;
  if (!project) content = html`<div className="empty">Ask your project lead to grant project access.</div>`;
  else if (view === "Overview")
    content = html`<${Overview} ...${common} runs=${runs} sets=${sets} detail=${focus}/>`;
  else if (view === "Datasets") content = html`<${Datasets} ...${common} sets=${sets}/>`;
  else if (view === "Evaluations")
    content = html`<${Heading} title="Evaluations" sub="Queued, completed and interrupted model runs."><button className="primary" onClick=${() =>
      go(
        "New evaluation"
      )}>＋ New evaluation</button></${Heading}><${Panel} title="Run history"><${RunList} runs=${runs} open=${open}/></${Panel}>`;
  else if (view === "New evaluation") content = html`<${NewRun} ...${common} sets=${sets} models=${models}/>`;
  else if (view === "Run detail")
    content = html`<${RunDetail} ...${common} key=${selected} data=${detail} page=${casePage} setPage=${setCasePage} refresh=${async () => {
      await refresh();
      await refreshDetail();
    }}/>`;
  else if (view === "Compare") content = html`<${Compare} ...${common} runs=${runs}/>`;
  else if (view === "Listening") content = html`<${Listening} ...${common} runs=${runs}/>`;
  else if (view === "Access") content = html`<${Access} ...${common}/>`;
  else if (view === "Models") content = html`<${Models} models=${models}/>${role==="lead"&&html`<${ModelAdmin} ...${common} models=${models}/>`}`;
  else if(view==="Playground") content=html`<${Playground} key=${project} ...${common} models=${models} sets=${sets}/>`;
  else if(view==="Dataset editor") content=html`<${Editor} key=${project} ...${common} sets=${sets} models=${models}/>`;
  else if(view==="Blind listening") content=html`<${Ballots} key=${project} ...${common}/>`;
  else
    content = html`<${Heading} title="Published results" sub="Redacted evidence approved by the project lead."/><${Panel} title="Release summaries"><${Table} heads=${[
      "Published",
      "Task",
      "Policy",
      "Cases",
    ]} rows=${pub.map((x) => [
      date(x.created),
      x.task.toUpperCase(),
      x.policy,
      x.planned ?? "Suppressed",
    ])} empty="No approved summaries are available."/></${Panel}>`;
  const opts = user.projects.map((p) => html`<option key=${p.id} value=${p.id}>${p.name}</option>`);
  return html`<div className="shell"><aside className="sidebar"><${Logo}/><nav className="nav" aria-label="Workspace navigation">${nav.map(
    (n) =>
      html`<button key=${n} aria-current=${view === n ? "page" : undefined} className=${
        view === n || (n === "Evaluations" && ["Run detail", "New evaluation"].includes(view)) ? "active" : ""
      } onClick=${() => go(n)}><${Icon} name=${n}/>${tr(n)}</button>`
  )}</nav><div className="team"><select aria-label="Project" value=${project} onChange=${(e) =>
    change(e.target.value)}>${opts}</select><div className="profile"><span className="avatar">${user.username
    .charAt(0)
    .toUpperCase()}</span><div>${user.username}<br/><small>${
    role ? pretty(role) : ""
  }</small></div><button className="quiet small" onClick=${exit}>Sign out</button></div></div></aside><main><div className="topbar"><span>Workspace</span><span>/</span><strong>${tr(
    view
  )}</strong><${LanguageToggle}/><select className="mobile-select" aria-label="Mobile project" value=${project} onChange=${(
    e
  ) => change(e.target.value)}>${opts}</select><span className="mode">${
    user.projects.find((x) => x.id === project)?.name
  }</span></div><div className="page">${
    err &&
    html`<div role="alert" className="alert"><div className="row"><span>${tr(
      err
    )}</span><button className="quiet small" onClick=${() => setErr("")}>Dismiss</button></div></div>`
  }${content}</div></main></div>`;
}
ReactDOM.createRoot(document.getElementById("root")).render(html`<${App}/>`);
