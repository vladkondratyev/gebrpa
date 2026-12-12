import { useEffect, useRef, useState } from "react";
import { api } from "../api";

export type PickOption = { block: string; params: Record<string, string>; text: string; score: number; count: number | null; note: string };
type Targets = { computer: { host: string; os: string } | null; robots: { name: string; os: string; busy: boolean; problem: string }[] };
type Session = {
  id: string; robot: string | null; error: string | null; round: number;
  state: "waiting" | "preparing" | "picking" | "picked" | "cancelled" | "error";
  result: { kind: "element" | "image"; title: string; window: string; options: PickOption[] } | null;
  test: { count: number; message: string } | null;
};
type Mode = "auto" | "element" | "image";

const RELEASES = "https://github.com/vladkondratyev/gebrpa/releases/latest";
const BLOCK_TITLE: Record<string, string> = {
  "vision.click_image": "клик по картинке", "vision.click_text": "клик по тексту", "vision.fill": "ввод в поле на экране",
  "vision.wait_image": "ждать картинку", "vision.wait_text": "ждать текст", "vision.find_image": "найти на экране", "vision.ocr": "распознать область",
};

/** При замене блока «Элемент есть?» ↔ «Найти на экране» ветки сохраняют смысл. */
export function renameOutput(name: string, outputs: string[]): string {
  if (outputs.includes(name) || name === "error") return name;
  const pair: Record<string, string> = { true: "found", false: "not_found", found: "true", not_found: "false" };
  return outputs.includes(pair[name]) ? pair[name] : outputs[0];
}

function quality(score: number): { text: string; cls: string } {
  if (score >= 75) return { text: "надёжный", cls: "status-success" };
  if (score >= 45) return { text: "средний", cls: "status-queued" };
  return { text: "хрупкий", cls: "status-failed" };
}

/** «Указать на экране»: выбор машины → ожидание щелчка → варианты, проверка, вставка в блок. */
export function PickerDialog({ block, page, onApply, onClose }: { block: string; page: { url: string; browser: string }; onApply: (o: PickOption) => void; onClose: () => void }) {
  const [targets, setTargets] = useState<Targets | null>(null);
  const [target, setTarget] = useState<string>(() => localStorage.getItem("picker.target") || "");
  const [mode, setMode] = useState<Mode>(block.startsWith("vision.") ? "image" : "auto");
  const web = block.startsWith("web.");
  const title = web ? "🎯 Указать на странице" : "🎯 Указать на экране";
  const [url, setUrl] = useState(page.url);
  const [code, setCode] = useState<string | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [chosen, setChosen] = useState(0);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sid = useRef<string | null>(null);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {  // окно закрыли — освобождаем робота
      alive.current = false;
      if (sid.current) api(`/api/picker/${sid.current}`, { method: "DELETE" }).catch(() => {});
      sid.current = null;
    };
  }, []);

  useEffect(() => {
    if (session) return;
    const load = () => api<Targets>("/api/picker/targets").then((t) => {
      if (!alive.current) return;
      setTargets(t);
      setTarget((cur) => cur === "pc" || t.robots.some((r) => `robot:${r.name}` === cur && !r.problem) ? cur : "pc");
    }).catch((e) => setError((e as Error).message));
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [session]);

  useEffect(() => {
    if (!session?.id) return;
    const t = setInterval(() => {
      api<Session>(`/api/picker/${session.id}/state`).then((s) => {
        if (!alive.current) return;
        setSession((cur) => (cur && s.round >= cur.round ? s : cur));
        if (s.test) setTesting(false);
      }).catch(() => {
        if (!alive.current) return;
        sid.current = null;
        setSession(null);
        setTesting(false);
        setError("Выбор закрыт: долго не было действий. Начните заново.");
      });
    }, 700);
    return () => clearInterval(t);
  }, [session?.id]);

  const start = async () => {
    setError(null);
    localStorage.setItem("picker.target", target);
    try {
      const s = await api<Session>("/api/picker", { method: "POST", json: { robot: target === "pc" ? null : target.slice(6), block, mode, ...(web ? { url: url.trim() && !/^https?:/i.test(url.trim()) ? `https://${url.trim()}` : url.trim(), browser: page.browser } : {}) } });
      sid.current = s.id;
      setChosen(0);
      setSession(s);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const command = async (json: object) => {
    setError(null);
    try {
      setSession(await api<Session>(`/api/picker/${session!.id}/command`, { method: "POST", json }));
    } catch (e) {
      setTesting(false);
      setError((e as Error).message);
    }
  };

  const repick = (m: Mode) => { setMode(m); setChosen(0); setTesting(false); command({ action: "repick", mode: m }); };
  const getCode = () => api<{ code: string }>("/api/picker/code", { method: "POST" }).then((r) => setCode(r.code)).catch((e) => setError((e as Error).message));

  const server = window.location.origin.replace(":5173", ":8000");
  const ready = target === "pc" ? !!targets?.computer : !!target;
  const options = session?.result?.options || [];
  const option = options[chosen];

  return (
    <div className="modal-backdrop">
      <div className="modal wide" role="dialog" aria-label={title.slice(3)}>
        <h3>{title}</h3>
        {error && <div className="error-box">{error}</div>}

        {!session && (
          <>
            <label className="field">
              <span>{web ? "Где открыть браузер" : "Где открыта программа"}</span>
              <select value={target} onChange={(e) => setTarget(e.target.value)}>
                <option value="pc">Мой компьютер{targets?.computer ? ` — ${targets.computer.host}` : " (не подключён)"}</option>
                {targets?.robots.map((r) => (
                  <option key={r.name} value={`robot:${r.name}`} disabled={!!r.problem}>
                    Робот {r.name}{r.problem ? ` — ${r.problem}` : r.busy ? " — занят, начнёт после запуска" : ""}
                  </option>
                ))}
              </select>
            </label>
            {target !== "pc" && <p className="muted small">Окно выбора появится на экране робота — подключитесь к нему по RDP или сядьте за эту машину.</p>}
            {target === "pc" && targets && !targets.computer && (
              <div className="info-box">
                <p>Подключите компьютер один раз на 12 часов: запустите <a href={RELEASES} target="_blank" rel="noreferrer">GebRPA Picker</a> (Windows, установка не нужна), введите адрес <code>{server}</code> и код:</p>
                {code ? <p className="pick-code">{code}</p> : <button onClick={getCode}>Получить код</button>}
                {code && <p className="small">Код действует 10 минут и срабатывает один раз. Если установлен Python: <code>python -m rpa_robot pick --server {server} --code {code}</code></p>}
              </div>
            )}
            {web ? (
              <label className="field">
                <span>Адрес страницы</span>
                <input value={url} placeholder="https://portal.company.ru" onChange={(e) => setUrl(e.target.value)} />
                <small className="muted">Браузер останется открытым: войдите один раз и выбирайте элементы дальше.</small>
              </label>
            ) : (
            <label className="field">
              <span>Что искать</span>
              <select value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
                <option value="auto">Автоматически: элементы окна, а где их нет — картинка</option>
                <option value="element">Только элементы окна</option>
                <option value="image">Картинка: Citrix, RDP, старые программы</option>
              </select>
            </label>
            )}
            <div className="modal-actions">
              <button className="secondary" onClick={onClose}>Отмена</button>
              <button disabled={!ready || (web && !url.trim())} onClick={start}>Начать</button>
            </div>
          </>
        )}

        {session && session.state !== "picked" && (
          <>
            {session.state === "waiting" && <p>{session.robot ? `Жду робота ${session.robot}…` : "Жду ваш компьютер…"}</p>}
            {session.state === "preparing" && <p>Перейдите в нужную программу и раскройте меню, если надо. Через несколько секунд экран замрёт.</p>}
            {session.state === "picking" && web && <p>Открылся браузер. Дойдите до нужной страницы, нажмите в нём «🎯 Выбрать элемент» и щёлкните по элементу. Если браузер уже был открыт, щёлкайте сразу.</p>}
            {session.state === "picking" && !web && <p>Экран замер: наведите курсор на элемент и щёлкните. Колёсико — крупнее или мельче, потянуть мышью — своя область, Tab — сменить режим, Esc — отмена.</p>}
            {session.state === "cancelled" && <p>Выбор отменён.</p>}
            {session.state === "error" && <div className="error-box">{session.error || "Не получилось выбрать элемент"}</div>}
            <div className="modal-actions">
              <button className="secondary" onClick={onClose}>Закрыть</button>
              {(session.state === "cancelled" || session.state === "error") && <button onClick={() => repick(mode)}>Попробовать ещё раз</button>}
            </div>
          </>
        )}

        {session?.state === "picked" && session.result && (
          <>
            <p>Выбрано: <b>{session.result.title}</b>{session.result.window && <span className="muted"> · {session.result.window}</span>}</p>
            <div className="pick-options">
              {options.map((o, i) => {
                const q = quality(o.score);
                return (
                  <label key={i} className={`pick-option ${i === chosen ? "selected" : ""}`}>
                    <input type="radio" name="pick" checked={i === chosen} onChange={() => setChosen(i)} />
                    <div>
                      {o.params.image ? <img src={o.params.image} alt="Образец" /> : <code>{o.text}</code>}
                      <div className="small">
                        <span className={`badge ${q.cls}`}>{q.text}</span>{" "}
                        {o.block !== block && BLOCK_TITLE[o.block] && <b>блок станет «{BLOCK_TITLE[o.block]}» · </b>}
                        <span className="muted">{o.note}</span>
                      </div>
                    </div>
                  </label>
                );
              })}
            </div>
            {testing ? <div className="info-box">{web ? "Ищу на открытой странице…" : "Покажите нужное окно: через 3 секунды найденное место подсветится на экране."}</div>
              : session.test && <div className={session.test.count === 1 ? "info-box" : "error-box"}>{session.test.message}</div>}
            <div className="modal-actions">
              <button className="secondary" onClick={onClose}>Отмена</button>
              {web ? null : session.result.kind === "element"
                ? <button className="secondary" onClick={() => repick("image")}>Выбрать как картинку</button>
                : <button className="secondary" onClick={() => repick("element")}>Выбрать как элемент</button>}
              <button className="secondary" onClick={() => repick(mode)}>Указать заново</button>
              <button className="secondary" disabled={!option || testing} onClick={() => { setTesting(true); command({ action: "test", block: option.block, params: option.params }); }}>Проверить</button>
              <button disabled={!option} onClick={() => option && onApply(option)}>Вставить в блок</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
