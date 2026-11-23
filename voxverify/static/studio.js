const L = (en, ar) => (currentLanguage() === "ar" ? ar : en);
Object.assign(arabicMessages, {
  Playground: "جرّب الآن",
  "Dataset editor": "محرر البيانات",
  "Blind listening": "استماع أعمى",
});
const liveModels = (models, task) =>
  models.filter((m) => m.task === task && !["waveform", "transcript"].includes(m.kind));
const opts = (items) => items.map((x) => html`<option key=${x.id} value=${x.id}>${x.name}</option>`);
const audioAt = (base, id) => html`<audio controls src=${base + "/playground/audio/" + id}></audio>`;
const consentText = () =>
  L(
    "I agree to send this trial to the selected model. Unsaved recordings expire after 24 hours.",
    "أوافق على إرسال التجربة للنموذج المختار. تنتهي صلاحية التسجيل المؤقت بعد ٢٤ ساعة."
  );
function useAction() {
  const [busy, B] = useState(false),
    [msg, M] = useState("");
  const lock = React.useRef(false),
    alive = React.useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  async function act(fn) {
    if (lock.current) return;
    lock.current = true;
    B(true);
    M("");
    try {
      await fn();
    } catch (e) {
      if (alive.current) M(e.message);
    } finally {
      lock.current = false;
      if (alive.current) B(false);
    }
  }
  return [act, busy, msg, M];
}
async function pcm16(blob, ctx) {
  const input = await ctx.decodeAudioData(await blob.arrayBuffer());
  if (input.duration > 61)
    throw Error(L("Maximum recording length is 60 seconds", "الحد الأقصى ٦٠ ثانية"));
  const frames = Math.min(960000, Math.ceil(input.duration * 16000));
  const offline = new OfflineAudioContext(1, frames, 16000),
    src = offline.createBufferSource();
  src.buffer = input;
  src.connect(offline.destination);
  src.start();
  const x = (await offline.startRendering()).getChannelData(0),
    buffer = new ArrayBuffer(44 + 2 * x.length),
    v = new DataView(buffer);
  function label(offset, s) {
    Array.from(s).forEach((c, i) => v.setUint8(offset + i, c.charCodeAt(0)));
  }
  label(0, "RIFF");
  v.setUint32(4, 36 + 2 * x.length, true);
  label(8, "WAVE");
  label(12, "fmt ");
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, 16000, true);
  v.setUint32(28, 32000, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  label(36, "data");
  v.setUint32(40, x.length * 2, true);
  x.forEach((a, i) =>
    v.setInt16(44 + i * 2, Math.round(Math.max(-1, Math.min(1, a)) * (a < 0 ? 32768 : 32767)), true)
  );
  return new File([buffer], "microphone.wav", { type: "audio/wav" });
}
function Recorder({ onFile, consent }) {
  const [state, S] = useState("idle"),
    [elapsed, T] = useState(0),
    [level, V] = useState(0),
    [err, E] = useState("");
  const ref = React.useRef({}),
    canvas = React.useRef(),
    active = ref.current;
  function release() {
    clearInterval(active.timer);
    active.stream?.getTracks().forEach((t) => t.stop());
    if (active.ctx && active.ctx.state !== "closed") active.ctx.close().catch(() => {});
  }
  useEffect(() => {
    active.alive = true;
    return () => {
      active.alive = false;
      if (active.rec?.state === "recording") active.rec.stop();
      release();
    };
  }, []);
  useEffect(() => {
    if (!consent) {
      active.discard = true;
      if (active.rec?.state === "recording") active.rec.stop();
    }
  }, [consent]);
  async function start() {
    if (active.starting || state !== "idle") return;
    active.starting = true;
    active.discard = false;
    E("");
    S("starting");
    try {
      if (!consent || !navigator.mediaDevices?.getUserMedia || !window.MediaRecorder)
        throw Error(
          L(
            "Allow the microphone on HTTPS or localhost, or attach a WAV file.",
            "اسمح بالميكروفون على HTTPS أو localhost، أو ارفع ملف WAV."
          )
        );
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      active.stream = stream;
      if (!active.alive || active.discard) {
        release();
        if (active.alive) S("idle");
        return;
      }
      const ctx = new AudioContext();
      active.ctx = ctx;
      await ctx.resume();
      if (!active.alive || active.discard) {
        release();
        if (active.alive) S("idle");
        return;
      }
      const rec = new MediaRecorder(stream);
      active.rec = rec;
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      ctx.createMediaStreamSource(stream).connect(analyser);
      const chunks = [],
        x = new Uint8Array(256),
        now = performance.now();
      rec.ondataavailable = (e) => {
        if (e.data.size) chunks.push(e.data);
      };
      rec.onstop = async () => {
        clearInterval(active.timer);
        stream.getTracks().forEach((t) => t.stop());
        if (!active.alive) return;
        if (active.discard) {
          release();
          S("idle");
          return;
        }
        S("encoding");
        try {
          const f = await pcm16(new Blob(chunks, { type: rec.mimeType }), ctx);
          if (active.alive && !active.discard) onFile(f);
        } catch (e) {
          if (active.alive) E(e.message);
        } finally {
          release();
          if (active.alive) {
            S("idle");
            V(0);
          }
        }
      };
      rec.onerror = () => {
        release();
        if (active.alive) {
          S("idle");
          E("Microphone recording failed");
        }
      };
      rec.start();
      S("recording");
      active.timer = setInterval(() => {
        const sec = (performance.now() - now) / 1000;
        T(Math.floor(sec));
        analyser.getByteTimeDomainData(x);
        V(Math.max(...x.map((v) => Math.abs(v - 128))) / 128);
        const c = canvas.current?.getContext("2d");
        if (c) {
          c.clearRect(0, 0, 256, 48);
          c.beginPath();
          x.forEach((v, i) => (i ? c.lineTo(i, (v * 48) / 256) : c.moveTo(i, (v * 48) / 256)));
          c.strokeStyle = "#178877";
          c.stroke();
        }
        if (sec >= 59.5 && rec.state === "recording") rec.stop();
      }, 100);
    } catch (e) {
      release();
      if (active.alive) {
        S("idle");
        E(e.message);
      }
    } finally {
      active.starting = false;
    }
  }
  return html`<div className="studio-rec"><button type="button" disabled=${
    !consent || ["starting", "encoding"].includes(state)
  } onClick=${() => (state === "recording" ? active.rec.stop() : start())}>${
    state === "recording" ? L("Stop", "إيقاف") : L("Record", "تسجيل")
  }</button><canvas ref=${canvas} width="256" height="48"/><meter min="0" max="1" value=${level}/><span>${elapsed}s</span><input aria-label="WAV / FLAC" type="file" accept=".wav,.flac" disabled=${
    !consent || state !== "idle"
  } onChange=${(e) => {
    if (e.target.files[0]) onFile(e.target.files[0]);
  }}/>${err}</div>`;
}
function Scores({ s }) {
  if (!s) return null;
  return html`<div><${Table} heads=${["Profile", "WER", "CER"]} rows=${[
    "strict",
    "standard",
    "lenient",
    "code_switch",
  ]
    .filter((k) => s[k])
    .map((k) => [k, pct(s[k].wer), pct(s[k].cer)])}/><p dir="auto">${s.normalized.alignment.map(
    (x, i) =>
      html`<span key=${i} className=${x.op === "equal" ? "tag" : "edit"}>${
        x.op === "equal" ? x.ref : (x.ref || "∅") + " → " + (x.hyp || "∅")
      }</span>`
  )}</p>${s.critical.map(
    (v, i) => html`<p key=${i}>${v.type} · ${v.expected} → ${v.observed || "∅"} · ${v.status}</p>`
  )}</div>`;
}
function Playground(props) {
  return html`<${Heading} title=${L("Speech playground","جرّب الآن")}/>
    <div className="speech-workspace">${["tts","stt"].map(task=>html`<section key=${task} className="speech-task" id=${"speech-"+task}><${SpeechTrial} ...${props} task=${task}/></section>`)}</div>`;
}

function RecordingPreview({file}) {
  const [url,setUrl]=useState("");
  useEffect(()=>{
    if(!file)return;
    const src=URL.createObjectURL(file);
    setUrl(src);
    return ()=>URL.revokeObjectURL(src);
  },[file]);
  return file&&url?html`<label>${L("Listen to your recording","اسمع تسجيلك")}<audio controls src=${url}/><a href=${url} download=${file.name}>${L("Download recording","نزّل التسجيل")}</a></label>`:null;
}
function ModelHub({base, task, selected, onReady}) {
  const [open, setOpen] = useState(false);
  const [repo, setRepo] = useState("");
  const [query, setQuery] = useState("");
  const [choices, setChoices] = useState([]);
  const [job, setJob] = useState({stage:"idle"});
  const [error, setError] = useState("");
  const [searching, setSearching] = useState(false);
  const [starting, setStarting] = useState(false);
  const endpoint = base + "/model-hub/job";
  const pending = ["checking", "downloading", "testing"].includes(job.stage);
  const accept = React.useRef(onReady);
  accept.current = onReady;
  const generation = React.useRef(0);

  useEffect(() => {
    let alive = true;
    const before = generation.current;
    api(endpoint + "?task=" + task).then(j => {
      if (!alive || before !== generation.current) return;
      if (["checking", "downloading", "testing"].includes(j.stage)) {
        setOpen(true);
        setRepo(j.repo);
        setJob(j);
      }
    }).catch(e => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [endpoint, task]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    setSearching(true);
    const timer = setTimeout(async () => {
      try {
        const results = await api(base + "/model-hub/catalog?task=" + task + "&q=" + encodeURIComponent(query));
        if (alive) { setChoices(results); setError(""); }
      } catch (e) {
        if (alive) { setChoices([]); setError(e.message); }
      } finally {
        if (alive) setSearching(false);
      }
    }, query ? 400 : 0);
    return () => { alive = false; clearTimeout(timer); };
  }, [base, open, query, task]);

  useEffect(() => {
    if (!pending) return;
    let alive = true, timer;
    const poll = async () => {
      try {
        const next = await api(endpoint + "?task=" + task);
        if (!alive) return;
        if (next.stage === "ready") {
          await accept.current(next.model_id);
          if (!alive) return;
        }
        setJob(next);
        setError(next.stage === "idle" ? L("Server restarted. Start the download again.", "الخادم أعاد التشغيل. ابدأ التنزيل مرة تانية.") : "");
        if (!["checking", "downloading", "testing"].includes(next.stage)) return;
      } catch (e) {
        if (alive) setError(e.message);
      }
      if (alive) timer = setTimeout(poll, 1100);
    };
    timer = setTimeout(poll, 500);
    return () => { alive = false; clearTimeout(timer); };
  }, [endpoint, pending, task]);

  async function install() {
    if (pending || starting || !repo.trim()) return;
    generation.current++;
    setStarting(true);
    setError("");
    try {
      setJob(await post(endpoint, {task, repo:repo.trim()}));
    } catch (e) { setError(e.message); }
    finally { setStarting(false); }
  }
  const labels = {
    checking:L("Checking model…","جاري فحص النموذج…"),
    downloading:L("Downloading files…","جاري تنزيل الملفات…"),
    testing:L("Testing local inference…","جاري تجربة النموذج على الخادم…"),
    ready:selected===job.model_id ? L("Ready and selected","جاهز وتم اختياره") : L("Installed","تم التثبيت"),
    failed:L("Installation failed","تعذّر تثبيت النموذج")
  };
  const activeRepo = repo.trim();
  const valid = /^[A-Za-z0-9_][\w.-]*\/[A-Za-z0-9_][\w.-]*$/.test(activeRepo);
  return html`<div className="hub-install">
    <button type="button" aria-expanded=${open} onClick=${()=>setOpen(!open)}>${L("Download a model","نزّل نموذج")}</button>
    ${open && html`<div className="form hub-controls">
      <small>${task==="stt"?L("Public Whisper and Wav2Vec2 CTC models on Hugging Face","نماذج Whisper وWav2Vec2 CTC العامة على Hugging Face"):L("Public VITS / MMS voices on Hugging Face","أصوات VITS وMMS العامة على Hugging Face")} · Safetensors</small>
      <label>${L("Search models","ابحث عن نموذج")}<input type="search" value=${query} onKeyDown=${e=>{if(e.key==="Enter")e.preventDefault();}} onChange=${e=>setQuery(e.target.value)}/></label>
      <label>${query?L("Search results","نتائج البحث"):L("Suggested models","نماذج مقترحة")}<select disabled=${pending||starting} value=${choices.includes(repo)?repo:""} onChange=${e=>setRepo(e.target.value)}>
        <option value="">${searching?L("Searching…","جاري البحث…"):choices.length?L("Choose a model","اختار نموذج"):L("No matches","مفيش نتائج")}</option>
        ${choices.map(id=>html`<option key=${id} value=${id}>${id}</option>`)}
      </select></label>
      <label>${L("Or enter a repository ID","أو اكتب معرّف المستودع")}<input dir="ltr" value=${repo} placeholder="owner/model" disabled=${pending||starting}
        onChange=${e=>setRepo(e.target.value)} onKeyDown=${e=>{if(e.key==="Enter"){e.preventDefault(); if(valid)install();}}}/></label>
      ${valid && html`<a href=${"https://huggingface.co/"+activeRepo} target="_blank" rel="noreferrer">${L("Model card and license","بطاقة النموذج وترخيصه")}</a>`}
      <button type="button" disabled=${!valid||pending||starting} onClick=${install}>${L("Download and use","نزّل واستخدم")}</button>
      ${labels[job.stage] && html`<div role="status"><strong>${labels[job.stage]}</strong> · <bdi>${job.repo}</bdi>
        ${job.stage==="downloading" && html`<small dir="ltr">${(job.downloaded/1048576).toFixed(1)} / ${(job.total/1048576).toFixed(1)} MiB · ${job.file}</small><progress max=${job.total||1} value=${job.downloaded||0}/>`}
        ${job.error && html`<p dir="auto">${job.error}</p>`}
        ${job.runtime_missing && html`<p>${L("On Windows, stop the server and open Start-VoxVerify.cmd. For another native installation, install requirements.txt in the server environment and restart. With Docker, rebuild the image with docker compose up --build -d. Then retry this model.", "على ويندوز، أوقف الخادم وافتح Start-VoxVerify.cmd. لو بتشغّل ببايثون، ثبّت requirements.txt في بيئة الخادم وأعد تشغيله. لو بتستخدم Docker شغّل docker compose up --build -d، وبعدها أعد محاولة تنزيل نفس النموذج.")}</p>`}</div>`}
      ${error && html`<p role="alert" dir="auto">${error}</p>`}
    </div>`}
  </div>`;
}

function SpeechTrial({ base, models, sets, refresh, task, role, go }) {
  const [consent, C] = useState(false),
    [file, F] = useState(null),
    [res, R] = useState(null),
    [check, H] = useState(null),
    [act, busy, msg, M] = useAction();
  const live = liveModels(models, task);
  async function execute(e) {
    e.preventDefault();
    const f = new FormData(e.currentTarget),
      data = Object.fromEntries(f);
    await act(async () => {
      R(null);
      H(null);
      let out, second;
      if (task === "stt") {
        if (!file) throw Error(L("Record or attach audio", "سجّل الصوت أو ارفعه"));
        f.set("file", file);
        out = await post(base + "/playground/stt", f);
      } else {
        const body = {
          model_id: data.model_id,
          text: data.reference_text,
          language: data.language,
          dialect: data.dialect,
          consent,
        };
        if (data.second === body.model_id)
          throw Error(L("Choose different voices", "اختار صوتين مختلفين"));
        if (data.blind) {
          if (!data.second) throw Error("Choose a second voice");
          const ballot = await post(base + "/blind", {
            ...body,
            second: data.second,
            assignee: data.assignee || "",
          });
          M(L("Ballot ready in Blind listening", "التصويت جاهز في الاستماع الأعمى") + " · " + ballot.id);
          return;
        }
        out = await post(base + "/playground/tts", body);
        if (data.second)
          second = await post(base + "/playground/tts", { ...body, model_id: data.second });
      }
      R({
        ...out,
        second,
        task,
        mid: data.model_id,
        textRef: data.reference_text,
        language: data.language,
        dialect: data.dialect,
      });
    });
  }
  async function save(e) {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.currentTarget));
    await act(async () => {
      const parent = sets.find((x) => x.id === d.parent);
      const out = await post(base + "/studio/datasets", {
        name: d.name || parent?.name || "Playground",
        task,
        parent: d.parent || null,
        allowed_models: d.allow ? [res.mid] : [],
        cases: [
          {
            sample_id: d.sid,
            reference_text: d.ref,
            dialect: res.dialect,
            language: res.language,
            clip: res.clip,
          },
        ],
      });
      await refresh();
      M(L("Saved dataset version", "تم حفظ إصدار البيانات") + " · " + out.id);
    });
  }
  const [selection,selectModel]=useState("");
  const chosen=live.find(m=>m.id===selection)||live.find(m=>m.languages?.includes("ar"))||live[0];
  const languages=chosen?.languages||[];
  const langDefault=languages.includes("ar")?"ar":languages[0]||"ar";
  const title=task==="tts"?L("Type text and listen","اكتب نص واسمعه"):L("Record your voice","سجّل صوتك");
  return html`<form className="panel padded form" onSubmit=${execute}><h2>${title}</h2>
  ${task==="stt"&&html`<small>${L("Record locally or attach a WAV/FLAC file. Listen before sending.","سجّل على جهازك أو ارفع ملف WAV/FLAC، واسمعه قبل الإرسال.")}</small><${Recorder} onFile=${F} consent=${true}/><${RecordingPreview} key=${file?.lastModified} file=${file}/>`}
  <label>${task==="tts"?L("Text to speak","النص المطلوب نطقه"):L("Expected transcript (optional)","النص المتوقع (اختياري)")}<textarea name="reference_text" dir="auto" rows=${task==="tts"?4:2} placeholder=${task==="tts"?L("Type or paste your text here","اكتب أو الصق النص هنا"):L("What did you say?","إيه الجملة اللي قلتها؟")} maxLength="2000" required=${task==="tts"}/></label>
  <label>${L("Model","النموذج")}<select name="model_id" required value=${chosen?.id||""} onChange=${e=>selectModel(e.target.value)}>${opts(live)}</select></label>
  ${role==="lead" && html`<${ModelHub} base=${base} task=${task} selected=${chosen?.id} onReady=${async id=>{await refresh();selectModel(id);}}/>`}
  ${!live.length&&html`<div className="notice">${task==="stt"?L("You can record and listen now. Transcription needs a live STT model.","تقدر تسجّل وتسمع دلوقتي. تحويل التسجيل لنص محتاج نموذج STT."):L("Add a synthesis model to generate audio.","أضف نموذج TTS لتوليد الصوت.")} ${role==="lead"&&html`<button type="button" onClick=${()=>go("Models")}>${L("Open models","افتح النماذج")}</button>`}</div>`}
  <label>${L("Language code","رمز اللغة")}<input name="language" key=${chosen?.id||task} defaultValue=${langDefault} required/></label>
  <details><summary>${L("Trial options","إعدادات التجربة")}</summary><label>${L("Dialect","اللهجة")}<input name="dialect" dir="auto"/></label>
  ${task==="stt"?html`<label>${L("Protected spans (optional JSON)","المقاطع المحمية (JSON اختياري)")}<textarea name="risk_spans" dir="ltr"/></label>`:html`<label>${L("Second voice (optional)","صوت ثانٍ (اختياري)")}<select name="second"><option value="">—</option>${opts(live)}</select></label><label><input name="blind" type="checkbox"/> ${L("Create blind ballot","إنشاء مقارنة عمياء")}</label><label>${L("Reviewer username (optional)","اسم المراجع (اختياري)")}<input name="assignee"/></label>`}</details>
  <label><input name="consent" type="checkbox" checked=${consent} onChange=${e=>C(e.target.checked)}/> ${consentText()}</label>
 <button className="primary" disabled=${busy || !consent || !live.length || (task==="stt"&&!file)}>${L(
    task==="tts"?"Generate audio":"Transcribe recording",
    task==="tts"?"حوّل النص لصوت":"حوّل التسجيل لنص"
  )}</button></form>
 ${
   res &&
   html`<section className="panel padded"><h2>${L("Trial result", "نتيجة التجربة")}</h2>${
     res.text && html`<p dir="auto">${res.text}</p>`
   }<p>${res.elapsed_s.toFixed(3)} s · RTF ${res.rtf.toFixed(3)}</p><div className="two">${[
     res,
     res.second,
   ]
     .filter(Boolean)
     .map(
       (r, i) =>
         html`<div key=${i}>${audioAt(base, r.clip)}${
           r.signal &&
           html`<p>DNSMOS ${r.dnsmos?.toFixed(2) ?? "—"} · ${L("Silence", "الصمت")} ${pct(
             r.signal.silence_fraction
           )} · Clipping ${pct(r.signal.clipping_fraction)}</p>`
         }</div>`
     )}</div><${Scores} s=${res.scores}/>
 ${
   task === "tts" &&
   html`<form className="form" onSubmit=${(e) => {
     e.preventDefault();
     const id = new FormData(e.currentTarget).get("verifier");
     act(async () =>
       H(await post(base + "/playground/" + res.clip + "/verify?model_id=" + encodeURIComponent(id), {}))
     );
   }}><label>ASR<select name="verifier" required>${opts(
     liveModels(models, "stt")
   )}</select></label><button disabled=${busy || !consent || !liveModels(models, "stt").length}>${L(
     "Verify pronunciation",
     "تحقق من النطق"
   )}</button></form>${check && html`<p dir="auto">${check.text}</p><${Scores} s=${check.scores}/>`}`
 }
 <form className="form" onSubmit=${save}><label>${L(
     "Append to version",
     "أضف إلى إصدار"
   )}<select name="parent"><option value="">${L("New dataset", "مجموعة جديدة")}</option>${opts(
     sets.filter((x) => x.task === task)
   )}</select></label><label>${L(
     "Dataset name",
     "اسم مجموعة البيانات"
   )}<input name="name"/></label><label>${L(
     "Case ID",
     "معرّف الحالة"
   )}<input name="sid" required defaultValue=${"trial-" + res.clip.slice(0, 8)}/></label><label>${L(
     "Reference",
     "النص المرجعي"
   )}<textarea key=${res.clip} name="ref" required dir="auto" defaultValue=${res.textRef}/></label>${
     models.some((m) => m.id === res.mid && m.kind === "rest") &&
     html`<label><input type="checkbox" name="allow"/> ${L(
       "Authorize this endpoint for the whole new dataset version",
       "السماح لهذا المحرك بمعالجة الإصدار الجديد بالكامل"
     )}</label>`
   }<button disabled=${busy}>${L("Save as case", "احفظ كحالة")}</button></form></section>`
 }<p role="status">${msg}</p>`;
}
function ModelAdmin({ base, models, refresh, go }) {
  const blank = {
    id: "",
    name: "",
    kind: "rest",
    task: "stt",
    languages: "ar",
    url: "",
    relative: "",
    token_env: "",
    previous: null,
  };
  const [draft, D] = useState(blank),
    [step, S] = useState(0),
    [act, busy, msg, M] = useAction();
  const set = (k, v) => {
    D({ ...draft, [k]: v });
    M("");
  };
  const field = (key, title, required = false) =>
    html`<label>${title}<input required=${required} value=${draft[key] || ""} onChange=${(e) =>
      set(key, e.target.value)}/></label>`;
  function request() {
    return {
      ...draft,
      languages: draft.languages
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean),
    };
  }
  async function edit(mid) {
    await act(async () => {
      const m = await api(base + "/models/manage/" + mid);
      D({
        ...blank,
        ...Object.fromEntries(Object.entries(m).filter(([k]) => k !== "revision")),
        id: mid,
        languages: m.languages.join(","),
        previous: m.revision,
      });
      S(1);
    });
  }
  return html`<section className="panel padded"><h2>${L(
    "Project models",
    "نماذج المشروع"
  )}</h2><div className="actions"><button onClick=${() => {
    D(blank);
    S(1);
    M("");
  }}>${L("Add model", "إضافة نموذج")}</button><button type="button" onClick=${()=>go("Playground")}>${L("Download models in Playground","نزّل النماذج من جرّب الآن")}</button>${models
    .filter((x) => x.managed)
    .map(
      (m) =>
        html`<button key=${m.id} onClick=${() => edit(m.id)}>${L("Edit", "تعديل")} · ${m.name} (r${
          m.revision
        })</button>`
    )}</div>
 ${
   step > 0 &&
   html`<form className="form" onSubmit=${(e) => {
     e.preventDefault();
     if (step === 1) {
       S(2);
       return;
     }
     act(async () => {
       const r = await post(base + "/models/manage", request());
       await refresh();
       S(0);
       M(L("Saved revision", "تم حفظ الإصدار") + " " + r.revision);
     });
   }}>
 ${
   step === 1
     ? html`<label>ID<input required disabled=${!!draft.previous} pattern="[A-Za-z0-9_-]+" value=${
         draft.id
       } onChange=${(e) => set("id", e.target.value)}/></label>${field("name", L("Name", "الاسم"), true)}
 <label>${L("Adapter", "المحرك")}<select value=${draft.kind} onChange=${(e) =>
         D({
           ...draft,
           kind: e.target.value,
           task: e.target.value === "hf-vits" ? "tts" : "stt",
           url: "",
           relative: "",
           token_env: "",
         })}><option value="rest">REST</option><option value="hf-whisper">Whisper</option><option value="hf-vits">VITS</option></select></label><label>${L(
         "Task",
         "المهمة"
       )}<select disabled=${draft.kind !== "rest"} value=${draft.task} onChange=${(e) =>
         set(
           "task",
           e.target.value
         )}><option value="stt">STT</option><option value="tts">TTS</option></select></label>${field(
         "languages",
         L("Languages (comma-separated)", "رموز اللغات مفصولة بفاصلة"),
         true
       )}
 <button>${L("Continue", "متابعة")}</button>`
     : html`${
         draft.kind === "rest"
           ? html`${field("url", L("Approved endpoint URL", "عنوان الخدمة المسموح"), true)}${field(
               "token_env",
               L("Bearer token environment name (optional)", "اسم متغير البيئة للتوثيق (اختياري)")
             )}`
           : field(
               "relative",
               L("Snapshot folder under VX_MODELS_DIR", "مجلد النموذج داخل VX_MODELS_DIR"),
               true
             )
       }<div className="actions"><button type="button" onClick=${() => S(1)}>${L(
         "Back",
         "رجوع"
       )}</button><button type="button" disabled=${busy} onClick=${() =>
         act(async () => {
           const r = await post(base + "/models/probe", request());
           M(r.elapsed_s.toFixed(3) + " s · " + JSON.stringify(r.result));
         })}>${L(
         "Test connection",
         "اختبار الاتصال"
       )}</button><button className="primary" disabled=${busy}>${L(
         "Save revision",
         "حفظ الإصدار"
       )}</button></div>`
 }</form>`
 }<p role="status">${msg}</p></section>`;
}
const templates = [
  ["Egyptian", "مصري", "التذكرة بخمستاشر جنيه"],
  ["Gulf", "خليجي", "أبغى أحجز موعد بكرة"],
  ["Levantine", "شامي", "بدي غيّر موعد الحجز"],
];
function Editor({ base, sets, models, refresh }) {
  const row = () => ({
    key: crypto.randomUUID(),
    sample_id: "case-" + crypto.randomUUID().slice(0, 8),
    reference_text: "",
    language: "ar",
    dialect: "",
    clip: null,
  });
  const [rows, X] = useState(() => [row()]),
    [task, T] = useState("tts"),
    [consent, C] = useState(false),
    [act, busy, msg, M] = useAction(),
    [parent, P] = useState(""),
    [name, N] = useState("");
  const patch = (key, obj) => X((old) => old.map((r) => (r.key === key ? { ...r, ...obj } : r)));
  async function attach(key, file) {
    await act(async () => {
      const f = new FormData();
      f.set("consent", String(consent));
      f.set("file", file);
      const r = await post(base + "/studio/recording", f);
      patch(key, { clip: r.clip });
    });
  }
  async function save(e) {
    e.preventDefault();
    const allow = new FormData(e.currentTarget).getAll("allow");
    await act(async () => {
      const r = await post(base + "/studio/datasets", {
        name,
        task,
        parent: parent || null,
        allowed_models: allow,
        cases: rows.map(({ key, ...fields }) => fields),
      });
      await refresh();
      P(r.id);
      X([row()]);
      M(L("Saved version", "تم حفظ الإصدار") + " · " + r.id + " · " + r.cases);
    });
  }
  return html`<${Heading} title=${L(
    "Dataset editor",
    "محرر البيانات"
  )}/><form className="panel padded form" onSubmit=${save}><label>${L(
    "Dataset name",
    "اسم المجموعة"
  )}<input required value=${name} onChange=${(e) => N(e.target.value)}/></label><label>${L(
    "Task",
    "المهمة"
  )}<select value=${task} onChange=${(e) => {
    T(e.target.value);
    P("");
    X((old) => old.map((r) => ({ ...r, clip: null })));
  }}><option value="tts">TTS</option><option value="stt">STT</option></select></label><label>${L(
    "Parent version",
    "الإصدار السابق"
  )}<select value=${parent} onChange=${(e) => P(e.target.value)}><option value="">—</option>${opts(
    sets.filter((x) => x.task === task)
  )}</select></label>
 ${
   task === "stt" &&
   html`<label><input type="checkbox" checked=${consent} onChange=${(e) => C(e.target.checked)}/> ${L(
     "Allow temporary recording for this dataset (24 hours).",
     "أوافق على التسجيل المؤقت للمجموعة لمدة ٢٤ ساعة."
   )}</label>`
 }
 <details><summary>${L(
   "Allowed REST models for this version",
   "محركات REST المسموح بها لهذا الإصدار"
 )}</summary>${models
    .filter((m) => m.kind === "rest")
    .map(
      (m) =>
        html`<label key=${m.id}><input type="checkbox" name="allow" value=${m.id}/> ${m.name}</label>`
    )}</details><div className="tablewrap"><table><thead><tr>${[
    "ID",
    L("Reference", "المرجع"),
    L("Dialect", "اللهجة"),
    L("Language", "اللغة"),
    L("Recording", "التسجيل"),
    "",
  ].map((s, i) => html`<th key=${i}>${s}</th>`)}</tr></thead><tbody>${rows.map(
    (r) =>
      html`<tr key=${r.key}>${["sample_id", "reference_text", "dialect", "language"].map(
        (k) =>
          html`<td key=${k}><input aria-label=${k} dir="auto" required=${k !== "dialect"} value=${
            r[k]
          } onChange=${(e) => patch(r.key, { [k]: e.target.value })}/></td>`
      )}<td>${
        task === "stt" &&
        html`<${Recorder} consent=${consent} onFile=${(f) => attach(r.key, f)}/>${
          r.clip && audioAt(base, r.clip)
        }`
      }</td><td><button type="button" onClick=${() =>
        X(rows.filter((v) => v.key !== r.key))}>×</button></td></tr>`
  )}</tbody></table></div>
 <div className="actions"><button type="button" onClick=${() => X([...rows, row()])}>${L(
    "Add row",
    "إضافة صف"
  )}</button>${templates.map(
    ([d, a, s]) =>
      html`<button type="button" key=${d} onClick=${() =>
        X([
          ...rows.filter((r) => r.reference_text || r.clip),
          { ...row(), dialect: d, reference_text: s },
        ])}>${L(d, a)}</button>`
  )}<button className="primary" disabled=${busy || !rows.length}>${L(
    "Save dataset version",
    "حفظ إصدار البيانات"
  )}</button></div></form><p role="status">${msg}</p>`;
}
function Ballots({ base, role }) {
  const [items, I] = useState([]),
    [summary, Y] = useState([]),
    [act, busy, msg, M] = useAction();
  async function load() {
    I(await api(base + "/blind"));
    if (role !== "reviewer") Y(await api(base + "/blind-results"));
  }
  useEffect(() => {
    act(load);
  }, [base]);
  return html`<${Heading} title=${L("Blind listening", "استماع أعمى")}/><button onClick=${() =>
    act(load)}>${L("Refresh", "تحديث")}</button><p role="status">${msg}</p>${
    !items.length && html`<p>${L("No assigned ballots.", "لا توجد مقارنات مسندة.")}</p>`
  }${items.map(
    (x) =>
      html`<section key=${x.id} className="panel padded"><h2>${L(
        "Voice preference",
        "تفضيل الصوت"
      )} · ${x.id.slice(0, 8)}</h2><div className="two">${["A", "B"].map(
        (k) =>
          html`<label key=${k}>${k}<audio controls src=${
            base + "/blind/" + x.id + "/audio/" + k
          }/></label>`
      )}</div>${
        x.vote
          ? html`<p>${L("Recorded vote", "التصويت المسجل")} · ${x.vote}</p>`
          : html`<div className="actions">${["A", "B", "tie"].map(
              (k) =>
                html`<button key=${k} disabled=${busy} onClick=${() =>
                  act(async () => {
                    const r = await post(base + "/blind/" + x.id + "/vote?choice=" + k, {});
                    await load();
                    M("A · " + r.voices[0].id + " / B · " + r.voices[1].id);
                  })}>${k === "tie" ? L("Tie", "تعادل") : k}</button>`
            )}</div>`
      }</section>`
  )}
 ${
   summary.length > 0 &&
   html`<${Table} heads=${["A", "B", L("Preference", "التفضيل")]} rows=${summary.map((r) => [
     r.voices[0].id + " · " + r.voices[0].revision,
     r.voices[1].id + " · " + r.voices[1].revision,
     r.vote,
   ])}/>`
 }`;
}

function ErrorTags({ counts }) {
  if (!counts || !Object.keys(counts).length) return null;
  const names = {
    Numbers: "الأرقام",
    Negation: "النفي",
    "Hamza spelling": "رسم الهمزة",
    "Latin-script words": "كلمات بحروف لاتينية",
    "Other spelling": "اختلافات إملائية أخرى",
    "Other edits in dialect speech": "أخطاء أخرى في كلام موسوم باللهجة",
    "Other edits": "أخطاء أخرى",
  };
  const max = Math.max(...Object.values(counts));
  return html`<section className="panel padded"><h2>${L(
    "Arabic word edits",
    "تصنيف أخطاء الكلمات العربية"
  )}</h2>${Object.entries(counts).map(
    ([k, n]) =>
      html`<div className="barrow" key=${k}><div className="row"><span>${L(
        k,
        names[k]
      )}</span><strong>${n}</strong></div><div className="track"><div className="fill" style=${{
        width: (100 * n) / max + "%",
      }}/></div></div>`
  )}</section>`;
}
