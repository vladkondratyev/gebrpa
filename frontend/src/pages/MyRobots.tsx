import { useState } from "react";
import { api, can, fmtTime, Me } from "../api";
import { navigate } from "../App";
import { usePolling } from "../components";

export type Check = { level: "green" | "yellow" | "red"; reasons: { node: string | null; title: string; level: string; text: string }[];
  violations: { node: string | null; title: string; text: string }[]; errors: string[]; approval: boolean; policy: string | null };
export type PersonalRobot = { id: number; name: string; description: string; version: number; desktop_version: number | null; owner: string;
  state: "draft" | "pending" | "active" | "blocked" | "stopped"; note: string; level: Check["level"]; reasons: Check["reasons"];
  violations: Check["violations"]; pending_version: number | null; release_id: number | null;
  rejected: { version: number; comment: string; by: string } | null };
export type Device = { id: number; username: string; hostname: string; os: string; version: string; last_seen: string };
export type Rules = { deny: string[]; allow: string[]; hosts: string[]; apps: string[]; folders: string[]; critical: string[];
  max_sends: number; max_minutes: number; approval: "risky" | "always"; grant_days: number };
type Overview = { enabled: boolean; can_create: boolean; policy: { name: string; rules: Rules } | null; devices: Device[]; robots: PersonalRobot[] };

export const LEVEL: Record<string, string> = { green: "безопасный", yellow: "нужно согласование", red: "под запретом" };
export const STATE: Record<string, string> = { draft: "черновик", pending: "ждёт согласования", active: "работает", blocked: "не разрешён", stopped: "остановлен" };

export function RiskBadge({ level, allowed }: { level: string; allowed?: boolean }) {
  return <span className={`risk risk-${level}`}>{level === "red" && allowed ? "высокий риск" : LEVEL[level]}</span>;
}

export function CheckResult({ c }: { c: Pick<Check, "level" | "reasons" | "violations"> & { errors?: string[] } }) {
  return (
    <ul className="check-list small">
      {(c.errors || []).map((e, i) => <li key={`e${i}`} className="bad">{e}</li>)}
      {c.violations.map((v, i) => <li key={`v${i}`} className="bad"><b>{v.title}</b>: {v.text}</li>)}
      {c.reasons.filter((r) => !c.violations.some((v) => v.node === r.node && v.node)).map((r, i) => <li key={`r${i}`} className="warn"><b>{r.title}</b>: {r.text}</li>)}
      {!c.errors?.length && !c.violations.length && !c.reasons.length && <li className="good">Ничего рискованного не найдено</li>}
    </ul>
  );
}

export async function publish(id: number, comment = ""): Promise<string> {
  const r = await api<{ status: string; check: Check }>(`/api/desktop/processes/${id}/publish`, { method: "POST", json: { comment } });
  return r.status === "pending" ? "Робот отправлен на согласование: его рассмотрит другой сотрудник с ролью «Разработчик»."
    : "Опубликовано. Робот появится в GebRPA Desktop в течение пяти минут или сразу по кнопке «Обновить».";
}

export function describeRules(r: Rules): string[] {
  const out = [];
  if (r.hosts.length) out.push(`сайты и серверы: только ${r.hosts.join(", ")}`);
  if (r.apps.length) out.push(`программы: только ${r.apps.join(", ")}`);
  if (r.folders.length) out.push(`папки: только ${r.folders.join(", ")}`);
  if (r.critical.length) out.push(`нельзя работать с: ${r.critical.join(", ")}`);
  if (r.deny.length) out.push(`запрещены блоки: ${r.deny.join(", ")}`);
  if (r.max_sends) out.push(`не больше ${r.max_sends} писем и сообщений за запуск`);
  if (r.max_minutes) out.push(`запуск — не дольше ${r.max_minutes} мин`);
  out.push(r.approval === "always" ? "каждую версию согласует другой сотрудник" : "согласуются только рискованные роботы");
  return out;
}

export default function MyRobots({ me }: { me: Me | null }) {
  const { data, error, reload } = usePolling(() => api<Overview>("/api/desktop/overview"), 10000);
  const [code, setCode] = useState<string | null>(null);
  const [name, setName] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const act = async (fn: () => Promise<string | void>) => {
    try { const text = await fn(); setMsg(text ? { ok: true, text } : null); }
    catch (e) { setMsg({ ok: false, text: (e as Error).message }); }
    reload();
  };
  const create = (e: React.FormEvent) => {
    e.preventDefault();
    act(async () => {
      const p = await api<{ id: number }>("/api/processes", { method: "POST", json: { name: name!.trim(), personal: true } });
      navigate(`/designer/${p.id}`);
    });
  };
  const connect = () => act(async () => { setCode((await api<{ code: string }>("/api/desktop/code", { method: "POST" })).code); });

  if (error) return <div className="page"><div className="error-box">{error}</div></div>;
  if (!data) return <div className="page muted">Загрузка…</div>;
  return (
    <div className="page">
      <header className="page-head">
        <h1>Мои роботы</h1>
        {data.can_create && <><button className="secondary" onClick={connect}>Подключить компьютер</button>
          <a className="button secondary" href="#/templates?personal=1">Из шаблона</a>
          <button onClick={() => setName("")}>Новый робот</button></>}
      </header>
      <p className="muted lead">Роботы, которых вы собрали для себя. Они работают на вашем компьютере, под вашей учётной записью и с вашими правами — через приложение GebRPA Desktop.</p>
      {msg && <div className={msg.ok ? "info-box" : "error-box"} onClick={() => setMsg(null)}>{msg.text}</div>}
      {!data.enabled && (
        <div className="empty">Личные роботы пока выключены. {can(me, "admin")
          ? <>Задайте правила в разделе <a href="#/desktop">«Роботы сотрудников»</a> — и сотрудники смогут собирать роботов для себя.</>
          : "Их включает администратор GebRPA."}</div>
      )}
      {data.enabled && !data.can_create && <div className="empty">Чтобы собирать роботов, нужна роль «Оператор» или выше.</div>}
      {code && (
        <section className="connect-box">
          <div><div className="muted small">Код, действует 10 минут</div><div className="pair-code">{code}</div></div>
          <ol className="small">
            <li>Запустите на своём компьютере <b>GebRPA Desktop</b> (если его нет — попросите администратора).</li>
            <li>Введите адрес сервера <code>{window.location.origin}</code> и этот код.</li>
          </ol>
          <button className="secondary small" onClick={() => setCode(null)}>Скрыть</button>
        </section>
      )}
      {data.enabled && data.can_create && data.robots.length === 0 && (
        <div className="empty">Роботов пока нет. Начните с простого: например, собрать строки из нескольких файлов Excel в один.</div>
      )}
      {data.robots.length > 0 && (
        <table className="table">
          <thead><tr><th>Робот</th><th>Проверка</th><th>Состояние</th><th>Версия</th><th /></tr></thead>
          <tbody>
            {data.robots.map((r) => (
              <tr key={r.id}>
                <td><a href={`#/designer/${r.id}`} className="strong">{r.name}</a><div className="muted small">{r.description}</div></td>
                <td><RiskBadge level={r.level} allowed={!r.violations.length} />{r.violations[0] && <div className="small muted">{r.violations[0].title}: {r.violations[0].text}</div>}</td>
                <td>{STATE[r.state]}{r.note && r.state !== "pending" && r.state !== "draft" && <div className="small muted">{r.note}</div>}
                  {r.rejected && <div className="small bad">Версию {r.rejected.version} отклонил {r.rejected.by}{r.rejected.comment ? `: ${r.rejected.comment}` : ""}</div>}</td>
                <td className="nowrap">{r.desktop_version ? `v${r.desktop_version}` : "—"}
                  {r.pending_version ? <div className="small muted">v{r.pending_version} на согласовании</div> : r.version !== r.desktop_version && <div className="small muted">v{r.version} не опубликована</div>}</td>
                <td className="actions">
                  {r.state !== "stopped" && !r.pending_version && (r.version !== r.desktop_version || r.state === "blocked") &&
                    <button className="small" disabled={(!r.desktop_version || r.version === r.desktop_version) && r.violations.length > 0} onClick={() => act(() => publish(r.id))}>Опубликовать</button>}
                  <a className="button secondary small" href={`#/jobs?process=${r.id}`}>Запуски</a>
                  {(r.desktop_version || r.pending_version) && <button className="secondary small" onClick={() => confirm(`Убрать «${r.name}» с ваших компьютеров? Сам робот останется здесь.`) && act(async () => { await api(`/api/desktop/processes/${r.id}/withdraw`, { method: "POST" }); })}>Снять</button>}
                  <button className="danger small" onClick={() => confirm(`Удалить «${r.name}»? Он пропадёт и с ваших компьютеров.`) && act(async () => { await api(`/api/processes/${r.id}`, { method: "DELETE" }); })}>Удалить</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {data.enabled && (
        <div className="grid2 my-foot">
          <section>
            <h3>Мои компьютеры</h3>
            {data.devices.length === 0 && <p className="muted small">Ещё не подключены.</p>}
            {data.devices.map((d) => (
              <div key={d.id} className="row small device">
                <span><b>{d.hostname || "компьютер"}</b> · {d.os} · GebRPA {d.version}<br /><span className="muted">на связи {fmtTime(d.last_seen)}</span></span>
                <span className="spacer" />
                <button className="secondary small" onClick={() => confirm(`Отключить «${d.hostname}»? Роботы на нём перестанут запускаться.`) && act(async () => { await api(`/api/desktop/devices/${d.id}`, { method: "DELETE" }); })}>Отключить</button>
              </div>
            ))}
          </section>
          {data.policy && <section><h3>Правила для вас</h3><ul className="small muted">{describeRules(data.policy.rules).map((x) => <li key={x}>{x}</li>)}</ul></section>}
        </div>
      )}
      {name !== null && (
        <div className="modal-backdrop" onClick={() => setName(null)}>
          <form className="modal" onSubmit={create} onClick={(e) => e.stopPropagation()}>
            <h3>Новый робот</h3>
            <label className="field"><span>Название</span><input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Сводка по заявкам" /></label>
            <div className="row end"><button type="button" className="secondary" onClick={() => setName(null)}>Отмена</button><button type="submit" disabled={!name.trim()}>Создать</button></div>
          </form>
        </div>
      )}
    </div>
  );
}
