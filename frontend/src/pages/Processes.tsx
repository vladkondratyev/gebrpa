import { useMemo, useState } from "react";
import { api, can, fmtTime, Me, Process } from "../api";
import { navigate } from "../App";
import { Menu, RunDialog, StatusBadge, usePolling } from "../components";
import { DescribeDialog } from "./Templates";

export default function Processes({ me }: { me: Me | null }) {
  const { data: all, error, reload } = usePolling(() => api<Process[]>("/api/processes"), 15000);
  const data = all?.filter((p) => p.level !== "personal");
  const dev = !me || can(me, "developer");
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);
  const [running, setRunning] = useState<Process | null>(null);
  const [describe, setDescribe] = useState(false);
  const [q, setQ] = useState("");
  const [folder, setFolder] = useState<string | null>(null);  // null — все, "" — без папки
  const [moving, setMoving] = useState<{ p: Process; folder: string; error?: string } | null>(null);
  const folders = useMemo(() => {
    const n = new Map<string, number>();
    (data || []).forEach((p) => n.set(p.folder || "", (n.get(p.folder || "") || 0) + 1));
    return [...n].sort((a, b) => (a[0] === "" ? 1 : b[0] === "" ? -1 : a[0].localeCompare(b[0], "ru")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [all]);
  const inFolder = folder !== null && folders.some(([f]) => f === folder) ? folder : null;
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = (data || []).filter((p) => (inFolder === null || (p.folder || "") === inFolder)
    && words.every((w) => `${p.name} ${p.description} ${p.folder || ""}`.toLowerCase().includes(w)));

  const move = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!moving) return;
    const { p } = moving;
    try {
      await api(`/api/processes/${p.id}`, { method: "PUT", json: { name: p.name, description: p.description, folder: moving.folder } });
      setMoving(null);
      reload();
    } catch (err) {
      setMoving({ ...moving, error: (err as Error).message });
    }
  };

  const importFile = async (file: File) => {
    try {
      const data = JSON.parse(await file.text());
      const r = await api<{ id: number; errors: string[] }>("/api/processes/import", {
        method: "POST",
        json: { name: data.name || file.name.replace(/\.json$/, ""), description: data.description || "",
                minutes_saved: data.minutes_saved || 0, definition: data.definition || data },
      });
      navigate(`/designer/${r.id}`);
    } catch (e) {
      alert(`Не удалось импортировать: ${(e as Error).message}`);
    }
  };

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const p = await api<Process>("/api/processes", { method: "POST", json: { name: name.trim() } });
      navigate(`/designer/${p.id}`);
    } catch (err) {
      setCreateError((err as Error).message);
    }
  };

  const openRun = async (p: Process) => {
    setRunning(await api<Process>(`/api/processes/${p.id}`));
  };

  const remove = async (p: Process) => {
    if (!confirm(`Удалить процесс «${p.name}» и его расписания? История запусков сохранится.`)) return;
    await api(`/api/processes/${p.id}`, { method: "DELETE" });
    reload();
  };

  return (
    <div className="page">
      <header className="page-head">
        <h1>Процессы</h1>
        {dev && <><label className="button secondary">
          Импорт JSON
          <input type="file" accept=".json,application/json" hidden onChange={(e) => e.target.files?.[0] && importFile(e.target.files[0])} />
        </label>
        <a className="button secondary" href="#/templates">Из шаблона</a>
        <button className="secondary" onClick={() => setDescribe(true)}>✨ По описанию</button>
        <button onClick={() => setCreating(true)}>Новый процесс</button></>}
      </header>
      {error && <div className="error-box">{error}</div>}
      {data && data.length === 0 && (
        <div className="empty">
          {!dev ? <>Общих процессов пока нет: их создают разработчики. Роботы для себя — в разделе <a href="#/my">«Мои роботы»</a>.</> : <>Процессов пока нет. Возьмите готовый из <a href="#/templates">галереи шаблонов</a>, опишите задачу словами
          (✨ По описанию) или соберите процесс в дизайнере.</>}
        </div>
      )}
      {data && data.length > 0 && (
        <>
        <div className="list-tools">
          <input className="search" type="search" placeholder="Поиск по названию и описанию" aria-label="Поиск процессов" value={q} onChange={(e) => setQ(e.target.value)} />
          {folders.some(([f]) => f) && (
            <div className="chips">
              <button className={`chip ${inFolder === null ? "on" : ""}`} onClick={() => setFolder(null)}>Все<span className="chip-n">{data.length}</span></button>
              {folders.map(([f, n]) => (
                <button key={f} className={`chip ${inFolder === f ? "on" : ""}`} onClick={() => setFolder(f)}>{f || "Без папки"}<span className="chip-n">{n}</span></button>
              ))}
            </div>
          )}
        </div>
        {shown.length === 0 ? <div className="empty">Ничего не нашлось. <button className="link" onClick={() => { setQ(""); setFolder(null); }}>Показать все</button></div> : (
        <table className="table process-table">
          <thead>
            <tr>
              <th>Процесс</th>
              <th>Последний запуск</th>
              <th>Следующий</th>
              <th>Версия</th>
              <th title="Экономия ручного труда за успешный запуск">Экономия</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {shown.map((p) => (
              <tr key={p.id}>
                <td className="process-name">
                  <a href={`#/designer/${p.id}`} className="strong">{p.name}</a>
                  {p.description && <div className="muted small one-line" title={p.description}>{p.description}</div>}
                </td>
                <td className="nowrap">
                  {p.last_job ? (
                    <a className="last-job" href={`#/jobs/${p.last_job.id}`}>
                      <StatusBadge status={p.last_job.status} /> <span className="muted small">{shortTime(p.last_job.at)}</span>
                    </a>
                  ) : <span className="muted">не запускался</span>}
                </td>
                <td className="nowrap">{p.next_run_at ? shortTime(p.next_run_at) : <span className="muted">—</span>}</td>
                <td className="nowrap" title={`Изменён ${fmtTime(p.updated_at)}`}>v{p.version}
                  {p.test_version ? <span className="env-badge env-test" title="Версия в тесте">т v{p.test_version}</span> : null}
                  {p.prod_version ? <span className="env-badge env-prod" title="Версия в проде">п v{p.prod_version}</span> : null}
                </td>
                <td className="muted nowrap">{p.minutes_saved ? `${p.minutes_saved} мин` : "—"}</td>
                <td className="actions">
                  <button className="secondary small" onClick={() => openRun(p)}>Запустить</button>
                  <Menu label={`Действия: ${p.name}`} items={[
                    { text: "Все запуски", href: `#/jobs?process=${p.id}` },
                    ...(p.can_edit ? [
                      { text: "Переместить в папку…", onClick: () => setMoving({ p, folder: p.folder || "" }) },
                      { text: "Удалить…", danger: true, onClick: () => remove(p) },
                    ] : []),
                  ]} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        )}
        </>
      )}

      {moving && (
        <div className="modal-backdrop" onClick={() => setMoving(null)}>
          <form className="modal" onSubmit={move} onClick={(e) => e.stopPropagation()}>
            <h3>Папка для «{moving.p.name}»</h3>
            <label className="field">
              <span>Папка</span>
              <input autoFocus list="folders" maxLength={100} placeholder="например, Казначейство" value={moving.folder}
                     onChange={(e) => setMoving({ ...moving, folder: e.target.value })} />
              <small className="muted">Выберите существующую или введите новую. Пустое поле — убрать из папки.</small>
            </label>
            <datalist id="folders">{folders.filter(([f]) => f).map(([f]) => <option key={f} value={f} />)}</datalist>
            {moving.error && <div className="error-box">{moving.error}</div>}
            <div className="row end">
              <button type="button" className="secondary" onClick={() => setMoving(null)}>Отмена</button>
              <button type="submit">Сохранить</button>
            </div>
          </form>
        </div>
      )}

      {creating && (
        <div className="modal-backdrop" onClick={() => setCreating(false)}>
          <form className="modal" onSubmit={create} onClick={(e) => e.stopPropagation()}>
            <h3>Новый процесс</h3>
            <label className="field">
              <span>Название</span>
              <input autoFocus value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            {createError && <div className="error-box">{createError}</div>}
            <div className="row end">
              <button type="button" className="secondary" onClick={() => setCreating(false)}>
                Отмена
              </button>
              <button type="submit" disabled={!name.trim()}>
                Создать
              </button>
            </div>
          </form>
        </div>
      )}
      {describe && <DescribeDialog onClose={() => setDescribe(false)} />}
      {running && (
        <RunDialog
          processId={running.id}
          definition={running.definition}
          envs={{ dev: running.version, test: running.test_version, prod: running.prod_version }}
          onClose={() => setRunning(null)}
          onStarted={(job) => navigate(`/jobs/${job.id}`)}
        />
      )}
    </div>
  );
}

/** «сегодня, 09:00» — в списке важнее близость, чем полная дата. */
function shortTime(iso: string): string {
  const d = new Date(iso);
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(d) - day(new Date())) / 86_400_000);
  const time = d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  const name = ({ "-1": "вчера", "0": "сегодня", "1": "завтра" } as Record<string, string>)[String(diff)];
  if (name) return `${name}, ${time}`;
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "short", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) }) + `, ${time}`;
}
