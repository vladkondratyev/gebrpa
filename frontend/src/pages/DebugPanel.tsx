import { useEffect, useRef, useState } from "react";
import { api, Definition } from "../api";
import { parseValue, showValue } from "../components";

export type DebugState = {
  id: string;
  status: "waiting" | "running" | "paused" | "success" | "failed" | "cancelled";
  remote?: boolean;
  robot?: string;
  robot_online?: boolean;
  node: string | null;
  breakpoints: string[];
  variables: Record<string, unknown>;
  trace: { node: string; handle: string | null; error: string | null; ms: number }[];
  logs: { ts: number; level: string; node: string | null; message: string }[];
  log_count: number;
  error: string | null;
  paused_error?: string | null;
  can_jump?: boolean;
  failed_node: string | null;
  outputs: Record<string, unknown>;
  selector_fixes: { node: string; old: string; new: string; reason: string }[];
};

/** Выполнить не весь процесс, а один блок или всё, что после него. */
export type DebugTarget = { id: string; only: boolean; vars: Record<string, unknown>; at: number };

function partial(def: Definition, t: DebugTarget): Definition {
  const start = def.nodes.find((n) => n.type === "core.start");
  if (!start || start.id === t.id) return def;
  const keep = new Set([t.id]);
  if (!t.only) {
    const queue = [t.id];
    while (queue.length) {
      const cur = queue.shift();
      def.edges.filter((e) => e.source === cur && !keep.has(e.target)).forEach((e) => { keep.add(e.target); queue.push(e.target); });
    }
  }
  return {
    ...def, tests: undefined,
    nodes: def.nodes.filter((n) => n === start || keep.has(n.id)),
    edges: [{ source: start.id, sourceHandle: "out", target: t.id }, ...(t.only ? [] : def.edges.filter((e) => keep.has(e.source) && keep.has(e.target)))],
  };
}

/** Значения, которые можно подставить снова: без обрезанных для показа и без скрытых секретов. */
function reusable(vars: Record<string, unknown>): { values: Record<string, unknown>; skipped: string[] } {
  const values: Record<string, unknown> = {};
  const skipped: string[] = [];
  Object.entries(vars).forEach(([k, v]) => {
    if (k === "last_error") return;
    const cutOff = v !== null && typeof v === "object" && "__truncated__" in v;
    if (cutOff || (JSON.stringify(v) ?? "").includes("***")) skipped.push(k);
    else values[k] = v;
  });
  return { values, skipped };
}

export type TestCase = {
  name: string;
  inputs?: Record<string, unknown>;
  mocks?: Record<string, unknown>;
  sandbox?: Record<string, boolean>;
  expect?: { status?: string; outputs?: Record<string, unknown>; visited?: string[]; not_visited?: string[] };
};

type TestReport = {
  passed: boolean;
  errors?: string[];
  coverage: number;
  not_covered: string[];
  results: { name: string; passed: boolean; failures: string[]; status: string; error: string | null; coverage: number }[];
};

const STATUS: Record<string, string> = { waiting: "ждёт робота", running: "выполняется", paused: "пауза", success: "завершён успешно", failed: "ошибка", cancelled: "остановлен" };

export function DebugPanel({
  processId, definition, breakpoints, onState, onClose, onSaveTest, target, onTarget, blockTitle,
}: {
  processId: number;
  definition: () => Definition;
  breakpoints: string[];
  onState: (s: DebugState | null) => void;
  onClose: () => void;
  onSaveTest: (t: TestCase) => void;
  target: DebugTarget | null;
  onTarget: (t: DebugTarget | null) => void;
  blockTitle: (id: string) => string;
}) {
  const def0 = definition();
  const defaults = () => Object.fromEntries(def0.variables.filter((v) => v.name).map((v) => [v.name, v.default]));
  const [inputs, setInputs] = useState(() => JSON.stringify(defaults(), null, 1));
  const [skipped, setSkipped] = useState<string[]>([]);
  const [pauseOnError, setPauseOnError] = useState(true);
  const sent = useRef<Record<string, string>>({});  // параметры блоков, которые уже знает сеанс
  const [external, setExternal] = useState(true);
  const [files, setFiles] = useState(true);
  const [step, setStep] = useState(false);
  const [state, setState] = useState<DebugState | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [watch, setWatch] = useState("");
  const [watchResult, setWatchResult] = useState<string | null>(null);
  const [tab, setTab] = useState<"vars" | "logs">("vars");
  const startedWith = useRef<{ inputs: Record<string, unknown>; sandbox: Record<string, boolean> } | null>(null);
  const live = state && (state.status === "running" || state.status === "paused" || state.status === "waiting");
  const [where, setWhere] = useState("");  // "" — сервер оркестратора, иначе имя робота
  const [robots, setRobots] = useState<{ name: string; online: boolean; os: string; current_job_id: number | null }[]>([]);
  useEffect(() => {
    api<{ name: string; online: boolean; os: string; current_job_id: number | null }[]>("/api/robots")
      .then((r) => setRobots(r.filter((x) => x.online))).catch(() => {});
  }, []);

  const update = (s: DebugState) => {
    setState(s);
    onState(s);
  };

  useEffect(() => {
    if (!state || !live) return;
    const t = window.setTimeout(async () => {
      try {
        update(await api<DebugState>(`/api/debug/${state.id}`));
      } catch (e) {
        setErr((e as Error).message);
      }
    }, state.status === "paused" ? 1500 : 400);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state]);

  // точки останова, изменённые на холсте во время сессии
  useEffect(() => {
    if (state && live) api(`/api/debug/${state.id}/command`, { method: "POST", json: { action: "breakpoints", breakpoints } }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [breakpoints.join(",")]);

  // «Только этот блок» / «Отсюда»: на паузе — в текущем сеансе, иначе — подготовить отдельный запуск
  useEffect(() => {
    if (!target) return;
    if (state?.status === "paused" && state.can_jump) {
      onTarget(null);
      command(target.only ? "jump" : "run_from", target.id);
      return;
    }
    if (live) {
      onTarget(null);
      setErr(state?.status === "paused" ? "Робот старой версии не умеет выполнять отдельный блок — обновите его" : "Сначала дождитесь паузы или остановите отладку");
      return;
    }
    const { values, skipped: no } = reusable(target.vars);
    setInputs(JSON.stringify({ ...defaults(), ...values }, null, 1));
    setSkipped(no);
    setState(null);
    onState(null);
    setErr(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target?.at]);
  const wholeProcess = () => { onTarget(null); setInputs(JSON.stringify(defaults(), null, 1)); setSkipped([]); };

  const paramsOf = (d: Definition) => Object.fromEntries(d.nodes.map((n) => [n.id, JSON.stringify(n.params || {})]));
  const start = async () => {
    setErr(null);
    const parsed = parseValue(inputs || "{}");
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      setErr("Входные данные — JSON-объект");
      return;
    }
    const sandbox = { external, files };
    const whole = definition();
    const def = target ? partial(whole, target) : whole;
    startedWith.current = target ? null : { inputs: parsed as Record<string, unknown>, sandbox };
    sent.current = paramsOf(def);
    try {
      update(await api<DebugState>("/api/debug", { method: "POST", json: { definition: def, inputs: parsed, breakpoints, step, pause_on_error: pauseOnError, sandbox, process_id: processId, robot: where || null } }));
    } catch (e) {
      const errors = (e as { details?: { errors?: string[] } }).details?.errors;
      setErr([(e as Error).message, ...(errors || [])].join("\n"));
    }
  };

  /** jump — выполнить блок node и снова встать на паузу; run_from — выполнить его и идти дальше. */
  const command = async (action: string, node?: string) => {
    if (!state) return;
    setErr(null);
    // селектор, исправленный во время паузы, должен сработать сразу — без перезапуска отладки
    const now = paramsOf(definition());
    const params = Object.fromEntries(Object.entries(now).filter(([id, p]) => id in sent.current && sent.current[id] !== p).map(([id, p]) => [id, JSON.parse(p)]));
    try {
      const s = await api<DebugState>(`/api/debug/${state.id}/command`, { method: "POST", json: { action, node: node ?? null, params } });
      Object.keys(params).forEach((id) => { sent.current[id] = now[id]; });
      update(s);
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const evaluate = async () => {
    if (!state || !watch.trim()) return;
    const r = await api<{ ok: boolean; value?: unknown; error?: string }>(`/api/debug/${state.id}/eval`, { method: "POST", json: { expression: watch } });
    setWatchResult(r.ok ? showValue(r.value) : `⚠ ${r.error}`);
  };

  const setVar = async (name: string, raw: string) => {
    if (!state) return;
    try {
      update(await api<DebugState>(`/api/debug/${state.id}/variables`, { method: "POST", json: { name, value: parseValue(raw) } }));
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (state?.status !== "paused") return;
      if (e.key === "F8") { e.preventDefault(); command("continue"); }
      if (e.key === "F10") { e.preventDefault(); if (state.paused_error) command("jump", state.node || undefined); else command("step"); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const saveAsTest = () => {
    if (!state || !startedWith.current) return;
    const name = prompt("Название теста", `Проверка от ${new Date().toLocaleDateString("ru-RU")}`);
    if (!name) return;
    onSaveTest({ name, inputs: startedWith.current.inputs, sandbox: startedWith.current.sandbox,
                 expect: { status: state.status, outputs: state.outputs } });
  };

  return (
    <div className="debug-panel">
      <div className="debug-head">
        <strong>🐞 Отладка</strong>
        {state && <span className={`badge status-${state.status === "paused" ? "queued" : state.status}`}>{STATUS[state.status]}{state.node && live ? ` · ${blockTitle(state.node)}` : ""}</span>}
        {target && !live && (
          <span className="target-chip">{target.only ? "Только блок" : "Начиная с блока"} «{blockTitle(target.id)}»
            <button className="link" onClick={wholeProcess} title="Отлаживать весь процесс" aria-label="Отлаживать весь процесс">✕</button>
          </span>
        )}
        <span className="spacer" />
        {state?.remote && <span className="muted small">на роботе {state.robot}</span>}
        {!live && (
          <>
            <select className="small" value={where} onChange={(e) => setWhere(e.target.value)} title="Где выполнять процесс под отладчиком">
              <option value="">на сервере</option>
              {robots.map((r) => (
                <option key={r.name} value={r.name}>на роботе {r.name}{r.current_job_id ? " (занят)" : ""}</option>
              ))}
            </select>
            <label className="checkbox small" title="HTTP, почта, 1С, ИИ, web, desktop, очереди и т.п. не вызываются: блоки возвращают заглушки"><input type="checkbox" checked={external} onChange={(e) => setExternal(e.target.checked)} /> Заглушки внешних систем</label>
            <label className="checkbox small" title="Перемещение, удаление и запись файлов не выполняются"><input type="checkbox" checked={files} onChange={(e) => setFiles(e.target.checked)} /> Не менять файлы</label>
            <label className="checkbox small" title="Если блок не сработал, процесс встанет на паузу: исправьте блок и повторите его, не начиная сначала"><input type="checkbox" checked={pauseOnError} onChange={(e) => setPauseOnError(e.target.checked)} /> Пауза при сбое</label>
            <label className="checkbox small"><input type="checkbox" checked={step} onChange={(e) => setStep(e.target.checked)} /> Пошагово с начала</label>
            <button className="small" onClick={start}>▶ {state ? "Заново" : "Начать"}</button>
          </>
        )}
        {state?.status === "paused" && (
          <>
            {state.paused_error ? (
              <>
                <button className="small" onClick={() => command("jump", state.node || undefined)} title="F10">↻ Повторить блок</button>
                <button className="secondary small" onClick={() => command("continue")} title="F8">Завершить с ошибкой</button>
              </>
            ) : (
              <>
                <button className="small" onClick={() => command("continue")} title="F8">▶ Продолжить</button>
                <button className="secondary small" onClick={() => command("step")} title="F10">⤼ Шаг</button>
              </>
            )}
          </>
        )}
        {live && <button className="danger small" onClick={() => command("stop")}>■ Стоп</button>}
        {state && !live && !target && startedWith.current && <button className="secondary small" onClick={saveAsTest}>Сохранить как тест</button>}
        <button className="link" onClick={() => { onState(null); onClose(); }} title="Закрыть">✕</button>
      </div>
      {err && <pre className="error-box">{err}</pre>}
      {!state && (
        <div className="debug-body">
          <label className="field debug-inputs">
            <span>{target ? "Переменные перед блоком (JSON)" : "Входные данные (JSON)"}</span>
            <textarea className="code" rows={4} value={inputs} onChange={(e) => setInputs(e.target.value)} />
          </label>
          {target && (
            <p className="muted small">
              {Object.keys(target.vars).length ? "Подставлены переменные последней отладки — их можно поправить." : "Отладки ещё не было, поэтому здесь только входные переменные. Впишите значения, которые нужны блоку."}
              {skipped.length > 0 && <> Слишком большие или секретные значения не подставлены: <b>{skipped.join(", ")}</b>.</>}
              {/^(web|excel|desktop|vision)\./.test(def0.nodes.find((n) => n.id === target.id)?.type || "") && !/^(web|excel)\.open$/.test(def0.nodes.find((n) => n.id === target.id)?.type || "") && (
                <> Отдельный запуск начинается с чистого листа: браузер, книга или окно ещё не открыты. Если они нужны блоку, отлаживайте весь процесс до паузы и нажмите «Только этот блок» там.</>
              )}
            </p>
          )}
          <p className="muted small">
            {where
              ? `Процесс выполнится на роботе ${where} — с его окнами, 1С, Citrix и сетевыми папками. Если робот занят, отладка начнётся после текущего запуска.`
              : "Отладка идёт на сервере оркестратора. Для окон, 1С и Citrix выберите робота."}{" "}
            Точка останова — галочка в свойствах блока (красная точка на холсте).
            Для блока можно задать свою заглушку: выход и значения переменных.
          </p>
        </div>
      )}
      {state && (
        <div className="debug-body">
          {state.paused_error && (
            <div className="error-box"><b>{blockTitle(state.node || "")}: </b>{state.paused_error}
              <div className="small">Процесс на паузе, всё открытое осталось на месте. Исправьте блок справа и нажмите «Повторить блок».</div></div>
          )}
          {state.error && <div className="error-box">{state.failed_node && <b>{blockTitle(state.failed_node)}: </b>}{state.error}</div>}
          {state.selector_fixes.length > 0 && (
            <div className="info-box">Самовосстановление: {state.selector_fixes.map((f) => `${f.node}: ${f.old} → ${f.new}`).join("; ")}</div>
          )}
          <div className="tabs-inline">
            <button className={tab === "vars" ? "on" : ""} onClick={() => setTab("vars")}>Переменные ({Object.keys(state.variables).length})</button>
            <button className={tab === "logs" ? "on" : ""} onClick={() => setTab("logs")}>Журнал ({state.log_count})</button>
          </div>
          {tab === "vars" ? (
            <div className="debug-vars">
              <table className="table compact">
                <tbody>
                  {Object.entries(state.variables).map(([k, v]) => (
                    <VarRow key={k} name={k} value={v} editable={state.status === "paused"} onSave={(raw) => setVar(k, raw)} />
                  ))}
                </tbody>
              </table>
              {live && (
                <div className="row">
                  <input className="code" placeholder="выражение, например len(строки) или row['Сумма'] * 2" value={watch} onChange={(e) => setWatch(e.target.value)} onKeyDown={(e) => e.key === "Enter" && evaluate()} />
                  <button className="secondary small" onClick={evaluate}>Вычислить</button>
                </div>
              )}
              {watchResult !== null && <pre className="code small">{watchResult}</pre>}
              {!live && Object.keys(state.outputs).length > 0 && <div className="small">Итог: <code>{showValue(state.outputs)}</code></div>}
            </div>
          ) : (
            <div className="debug-logs">
              {state.logs.slice(-300).map((l, i) => (
                <div key={i} className={`log-line level-${l.level}`}><span className="muted">{l.node ? blockTitle(l.node) : "—"}</span> {l.message}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function VarRow({ name, value, editable, onSave }: { name: string; value: unknown; editable: boolean; onSave: (raw: string) => void }) {
  const [edit, setEdit] = useState<string | null>(null);
  const text = showValue(value);
  return (
    <tr>
      <td className="strong code">{name}</td>
      <td className="code var-value">
        {edit === null ? (
          <span onDoubleClick={() => editable && setEdit(text)} title={editable ? "Двойной щелчок — изменить" : ""}>{text.length > 300 ? text.slice(0, 300) + "…" : text}</span>
        ) : (
          <input autoFocus value={edit} onChange={(e) => setEdit(e.target.value)} onBlur={() => setEdit(null)}
                 onKeyDown={(e) => { if (e.key === "Enter") { onSave(edit); setEdit(null); } if (e.key === "Escape") setEdit(null); }} />
        )}
      </td>
    </tr>
  );
}

export function TestsSection({ processId, tests, onChange, beforeRun }: {
  processId: number; tests: TestCase[]; onChange: (t: TestCase[]) => void; beforeRun: () => Promise<Definition | null>;
}) {
  const [report, setReport] = useState<TestReport | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    const definition = await beforeRun();
    if (!definition) return;
    setBusy(true);
    try {
      setReport(await api<TestReport>(`/api/processes/${processId}/test`, { method: "POST", json: { definition } }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <h4>Тесты процесса</h4>
      <p className="muted small">
        Пробные запуски с заглушками и проверкой итога. Создайте тест кнопкой «Сохранить как тест» в отладке. В CI:
        <code> python -m rpa_robot test процесс.json</code>
      </p>
      {tests.map((t, i) => {
        const r = report?.results.find((x) => x.name === t.name);
        return (
          <div key={i} className="row small test-row">
            <span>{r ? (r.passed ? "✅" : "❌") : "•"}</span>
            <span className="strong">{t.name}</span>
            <button className="link small" onClick={() => onChange(tests.filter((_, j) => j !== i))}>удалить</button>
            {r && !r.passed && <div className="error-text small">{r.failures.join("; ")}</div>}
          </div>
        );
      })}
      <button className="secondary small" onClick={run} disabled={busy}>{busy ? "Выполняю…" : tests.length ? "▶ Запустить тесты" : "▶ Пробный запуск"}</button>
      {report && (
        <div className={report.passed ? "info-box small" : "error-box small"}>
          {report.errors?.length ? report.errors.join("; ") : <>
            {report.passed ? "Все тесты прошли" : "Есть падения"} · покрытие блоков {Math.round(report.coverage * 100)}%
            {report.not_covered.length > 0 && <> · не выполнялись: {report.not_covered.join(", ")}</>}
            {!tests.length && report.results[0] && !report.results[0].passed && <> · {report.results[0].failures.join("; ")}</>}
          </>}
        </div>
      )}
    </>
  );
}
