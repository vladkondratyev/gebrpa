import { useEffect, useRef, useState } from "react";
import { api, ArtifactInfo, can, duration, fetchBlob, fmtMs, fmtTime, Job, LogLine, Me, SOURCE_LABEL } from "../api";
import { navigate } from "../App";
import { ConnectRobot, showValue, StatusBadge } from "../components";
import { Icon } from "../icons";

const ACTIVE = ["queued", "running"];

type Explain = { source: "ai" | "rules" | "none"; cause: string; fix: string; params: Record<string, unknown> | null; confidence: string;
  node: { id: string; type: string; label: string; params: Record<string, unknown> } | null; ai_error?: string };

function ExplainPanel({ job, me }: { job: Job; me: Me | null }) {
  const [ex, setEx] = useState<Explain | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setMsg(null);
    try { setEx(await api<Explain>(`/api/jobs/${job.id}/explain`, { method: "POST" })); }
    catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  const apply = async () => {
    if (!ex?.params) return;
    try {
      const r = await api<{ version: number }>(`/api/jobs/${job.id}/explain/apply`, { method: "POST", json: { params: ex.params } });
      setMsg(`Исправление применено — версия процесса ${r.version}. Запустите процесс снова.`);
    } catch (e) { setMsg((e as Error).message); }
  };
  const show = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));
  return (
    <div className="explain">
      {!ex && <button className="small" onClick={run} disabled={busy}>{busy ? "Разбираю…" : "✨ Разобрать ошибку"}</button>}
      {ex && (
        <div className="explain-box">
          <div className="small muted">{ex.source === "ai" ? `Разбор ИИ${ex.confidence ? ` · уверенность ${ex.confidence}` : ""}` : "Разбор по правилам"}{ex.node ? ` · блок «${ex.node.label || ex.node.id}» (${ex.node.type})` : ""}</div>
          <p><b>Причина.</b> {ex.cause}</p>
          <p><b>Что сделать.</b> {ex.fix}</p>
          {ex.params && ex.node && (
            <>
              <table className="table compact">
                <thead><tr><th>Параметр</th><th>Было</th><th>Предлагается</th></tr></thead>
                <tbody>{Object.entries(ex.params).map(([k, v]) => (
                  <tr key={k}><td className="code small">{k}</td><td className="code small"><s>{show(ex.node!.params[k] ?? "")}</s></td><td className="code small">{show(v)}</td></tr>
                ))}</tbody>
              </table>
              {can(me, "developer") && job.process_id && <button className="small" onClick={apply}>Применить исправление (новая версия процесса)</button>}
            </>
          )}
          {ex.ai_error && <div className="muted small">Модель ИИ недоступна: {ex.ai_error}</div>}
        </div>
      )}
      {msg && <div className="info-box small">{msg}</div>}
    </div>
  );
}

export default function JobDetail({ jobId, me }: { jobId: number; me?: Me | null }) {
  const [job, setJob] = useState<Job | null>(null);
  const [logs, setLogs] = useState<LogLine[]>([]);
  const [artifacts, setArtifacts] = useState<ArtifactInfo[]>([]);
  const [fixes, setFixes] = useState<{ id: number; node_id: string; old: string; new: string; reason: string; status: string }[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [showDebug, setShowDebug] = useState(false);
  const lastId = useRef(0);
  const logBox = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    let timer: number;
    const tick = async () => {
      try {
        const [j, newLogs] = await Promise.all([
          api<Job>(`/api/jobs/${jobId}`),
          api<LogLine[]>(`/api/jobs/${jobId}/logs?after=${lastId.current}`),
        ]);
        if (!alive) return;
        setJob(j);
        if (newLogs.length) {
          lastId.current = newLogs[newLogs.length - 1].id;
          setLogs((l) => [...l, ...newLogs]);
        }
        setArtifacts(await api<ArtifactInfo[]>(`/api/jobs/${jobId}/artifacts`));
        setFixes(await api(`/api/selector-fixes?job_id=${jobId}&status=all`));
        if (ACTIVE.includes(j.status)) timer = window.setTimeout(tick, 1500);
      } catch (e) {
        if (alive) setError((e as Error).message);
      }
    };
    tick();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [jobId]);

  useEffect(() => {
    const el = logBox.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80) el.scrollTop = el.scrollHeight;
  }, [logs]);

  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const retry = async () => {
    setRetrying(true);
    setRetryError(null);
    try { navigate(`/jobs/${(await api<Job>(`/api/jobs/${jobId}/retry`, { method: "POST" })).id}`); }
    catch (e) { setRetryError((e as Error).message); setRetrying(false); }
  };
  const cancel = async () => setJob(await api<Job>(`/api/jobs/${jobId}/cancel`, { method: "POST" }));

  if (error) return <div className="page"><div className="error-box">{error}</div></div>;
  if (!job) return <div className="page muted">Загрузка…</div>;

  const nodeName = (id: string | null) => (id ? job.nodes?.[id] || id : "");
  const shots = artifacts.filter((a) => a.node_id && a.node_id === job.failed_node && a.content_type.startsWith("image/"));
  const errorShot = job.status === "failed" ? shots[shots.length - 1] : undefined;
  const files = artifacts.filter((a) => !a.content_type.startsWith("video/") && a !== errorShot);
  const hasData = Object.keys(job.inputs || {}).length + Object.keys(job.outputs || {}).length > 0;
  const visible = showDebug ? logs : logs.filter((l) => l.level !== "debug");

  return (
    <div className="page">
      <a href="#/jobs" className="link small">← Запуски</a>
      <header className="page-head">
        <h1>
          Запуск #{job.id}: {job.process_name} <span className="muted">v{job.process_version}</span>{job.environment && job.environment !== "dev" && <span className={`env-badge env-${job.environment}`}>{job.environment === "prod" ? "прод" : job.environment === "desktop" ? "ПК сотрудника" : "тест"}</span>}
        </h1>
        <StatusBadge status={job.status} />
        {ACTIVE.includes(job.status) && (
          <button className="danger" onClick={cancel} disabled={job.cancel_requested}>
            {job.cancel_requested ? "Останавливается…" : "Остановить"}
          </button>
        )}
        {job.can_retry && (
          <button className="secondary" onClick={retry} disabled={retrying} title="Новый запуск с теми же входными данными, метками и роботом — на текущей версии процесса">
            <Icon name="repeat" /> Повторить
          </button>
        )}
      </header>

      {retryError && <div className="error-box">Не удалось повторить: {retryError}</div>}
      <div className="cards">
        <div className="card"><div className="muted small">Запущен</div>{SOURCE_LABEL[job.source] || job.source}{job.started_by && job.source !== "schedule" ? <span className="muted"> · {job.started_by}</span> : null}</div>
        <div className="card"><div className="muted small">Робот</div>{job.executed_by || "—"}</div>
        <div className="card"><div className="muted small">Создан</div>{fmtTime(job.created_at)}</div>
        <div className="card"><div className="muted small">Начат</div>{fmtTime(job.started_at)}</div>
        <div className="card"><div className="muted small">Длительность</div>{duration(job.started_at, job.finished_at)}</div>
      </div>

      {job.waiting && (
        <div className={job.waiting.code === "busy" || job.waiting.code === "soon" ? "info-box" : "warn-box"}>
          <strong>Почему запуск ждёт</strong>
          <p>{job.waiting.text}</p>
          {job.waiting.need_robot && <ConnectRobot tags={job.required_tags} />}
          {job.waiting.code === "tags" && <a href="#/robots">Посмотреть роботов и их метки</a>}
        </div>
      )}

      {job.error && (
        <div className={`error-box ${errorShot ? "with-shot" : ""}`}>
          <div>
          <strong>Ошибка{job.failed_node ? ` в блоке «${nodeName(job.failed_node)}»` : ""}</strong>
          {job.failed_node && job.process_id && (
            <a className="link small" href={`#/designer/${job.process_id}?node=${encodeURIComponent(job.failed_node)}`}>
              {" "}показать блок в дизайнере
            </a>
          )}
          <pre>{job.error}</pre>
          {job.status === "failed" && <ExplainPanel job={job} me={me ?? null} />}
          </div>
          {errorShot && <ArtifactThumb a={errorShot} caption="Экран в момент ошибки" />}
        </div>
      )}

      {job.path && job.path.length > 0 && (
        <section>
          <h3>Путь по блокам</h3>
          <RunPath job={job} nodeName={nodeName} />
        </section>
      )}

      {hasData && (
        <div className="grid2">
          <Values title="Входные данные" data={job.inputs} />
          <Values title="Результат" data={job.outputs} />
        </div>
      )}

      {fixes.length > 0 && (
        <section>
          <h3>Самовосстановление селекторов</h3>
          <p className="muted small">Робот не нашёл элементы по старым селекторам и подобрал новые. Применить исправления можно в дизайнере процесса.</p>
          <table className="table compact">
            <tbody>
              {fixes.map((f) => (
                <tr key={f.id}>
                  <td>{job?.process_id ? <a href={`#/designer/${job.process_id}?node=${f.node_id}`}>{nodeName(f.node_id)}</a> : nodeName(f.node_id)}</td>
                  <td className="code small"><s>{f.old}</s> → {f.new}</td>
                  <td className="small">{f.reason}</td>
                  <td className="small">{({ new: "ожидает", applied: "применено", dismissed: "отклонено" } as Record<string, string>)[f.status]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {artifacts.some((a) => a.content_type.startsWith("video/")) && (
        <section>
          <h3>Видеозапись</h3>
          <div className="videos">
            {artifacts.filter((a) => a.content_type.startsWith("video/")).map((a) => <ArtifactVideo key={a.id} a={a} />)}
          </div>
        </section>
      )}

      {files.length > 0 && (
        <section>
          <h3>Скриншоты и файлы</h3>
          <div className="artifacts">
            {files.map((a) => <ArtifactThumb key={a.id} a={a} node={nodeName(a.node_id)} />)}
          </div>
        </section>
      )}

      <section>
        <div className="row">
          <h3>Журнал</h3>
          <span className="spacer" />
          <label className="checkbox small">
            <input type="checkbox" checked={showDebug} onChange={(e) => setShowDebug(e.target.checked)} /> отладка
          </label>
        </div>
        <div className="log" ref={logBox}>
          {visible.length === 0 && <div className="muted">Записей пока нет.</div>}
          {visible.map((l) => (
            <div key={l.id} className={`log-line lvl-${l.level}`}>
              <span className="log-ts">{new Date(l.ts).toLocaleTimeString("ru-RU")}</span>
              <span className="log-node" title={l.node_id || ""}>{nodeName(l.node_id)}</span>
              <span className="log-msg">{l.message}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

/** Пройденные блоки по порядку: сколько раз, сколько времени, чем кончилось. */
function RunPath({ job, nodeName }: { job: Job; nodeName: (id: string | null) => string }) {
  const [all, setAll] = useState(false);
  const path = job.path || [];
  const max = Math.max(1, ...path.map((p) => p.ms));
  const LIMIT = 30;
  const shown = all ? path : path.filter((p, i) => i < LIMIT || p.node === job.failed_node);
  return (
    <div className="run-path">
      {shown.map((p) => {
        const failed = p.status === "error" && p.node === job.failed_node;
        const kind = failed ? "failed" : p.status === "cancelled" ? "cancelled" : p.errors ? "handled" : "ok";
        const hint = { failed: "Сбой", cancelled: "Остановлен на этом блоке", handled: "Были сбои — сработала ветка «ошибка» или повтор", ok: "Выполнен" }[kind];
        return (
          <div key={p.node} className={`run-step ${kind}`}>
            <span className="run-mark" role="img" aria-label={hint} title={hint}><Icon name={kind === "ok" ? "check" : kind === "cancelled" ? "stop" : "cross"} size={13} /></span>
            <span className="run-name">
              {job.process_id ? <a href={`#/designer/${job.process_id}?node=${encodeURIComponent(p.node)}`}>{nodeName(p.node)}</a> : nodeName(p.node)}
              {p.runs > 1 && <span className="muted small"> × {p.runs.toLocaleString("ru-RU")}</span>}
              {p.errors > 0 && !failed && <span className="small run-errors"> сбоев: {p.errors}</span>}
            </span>
            <span className="run-bar"><i style={{ width: `${(p.ms * 100) / max}%` }} /></span>
            <span className="run-ms">{fmtMs(p.ms)}</span>
          </div>
        );
      })}
      {shown.length < path.length && <button className="link small" onClick={() => setAll(true)}>Показать все блоки ({path.length})</button>}
    </div>
  );
}

function Values({ title, data }: { title: string; data: Record<string, unknown> }) {
  const rows = Object.entries(data || {});
  return (
    <section>
      <h3>{title}</h3>
      {rows.length === 0 ? <p className="muted small">Нет</p> : (
        <table className="table compact values">
          <tbody>
            {rows.map(([k, v]) => (
              <tr key={k}>
                <td className="strong">{k}</td>
                <td>{v !== null && typeof v === "object" ? <pre className="code">{JSON.stringify(v, null, 2)}</pre> : showValue(v) || <span className="muted">пусто</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function ArtifactVideo({ a }: { a: ArtifactInfo }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let u: string | null = null;
    fetchBlob(`/api/artifacts/${a.id}`).then((x) => setUrl((u = x))).catch(() => {});
    return () => {
      if (u) URL.revokeObjectURL(u);
    };
  }, [a.id]);
  return (
    <figure className="video">
      {url ? <video src={url} controls preload="metadata" /> : <div className="file">загрузка…</div>}
      <figcaption className="muted small">
        {a.name}{a.node_id ? ` · блок ${a.node_id}` : ""} · {url && <a href={url} download={a.name}>скачать</a>}
      </figcaption>
    </figure>
  );
}

function ArtifactThumb({ a, node, caption }: { a: ArtifactInfo; node?: string; caption?: string }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let u: string | null = null;
    fetchBlob(`/api/artifacts/${a.id}`).then((x) => setUrl((u = x))).catch(() => {});
    return () => {
      if (u) URL.revokeObjectURL(u);
    };
  }, [a.id]);
  return (
    <a className="artifact" href={url || undefined} target="_blank" rel="noreferrer" download={a.content_type.startsWith("image/") ? undefined : a.name}>
      {url && a.content_type.startsWith("image/") ? <img src={url} alt={a.name} /> : <div className="file">{a.name}</div>}
      <div className="muted small">{caption || `${a.name}${node ? ` · ${node}` : ""}`}</div>
    </a>
  );
}
