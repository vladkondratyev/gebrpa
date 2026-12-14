import { useState } from "react";
import { api, can, fmtTime, Me, STATUS_LABEL } from "../api";
import { usePolling } from "../components";
import { Device, describeRules, PersonalRobot, RiskBadge, Rules, STATE } from "./MyRobots";

type Row = PersonalRobot & { runs: number; failed: number; hours_saved: number; last_run_at: string | null; last_status: string | null;
  owner_active: boolean | null; secrets: string[]; uses: string[] };
type Registry = { enabled: boolean; robots: Row[]; devices: Device[] };
type Policy = { id: number; name: string; is_default: boolean; users: string[]; rules: Rules; updated_by: string; updated_at: string };
type Policies = { defaults: Rules; policies: Policy[] };
type Draft = { id?: number; is_default: boolean; name: string; users: string; rules: Rules; lists: Record<string, string> };

const LISTS: { key: "hosts" | "apps" | "folders" | "critical" | "deny" | "allow"; label: string; help: string; sample: string }[] = [
  { key: "hosts", label: "Разрешённые сайты и серверы", help: "По одному в строке, поддомены разрешены тоже. Пусто — любые.", sample: "company.ru" },
  { key: "apps", label: "Разрешённые программы", help: "Имя файла программы. Пусто — любые.", sample: "excel\noutlook" },
  { key: "folders", label: "Разрешённые папки", help: "Вместе с вложенными; ~ — папка сотрудника. Пусто — любые.", sample: "~/Documents" },
  { key: "critical", label: "Критичные системы", help: "Сайты и программы, к которым личные роботы не подключаются никогда.", sample: "abs.company.ru\n1cv8" },
  { key: "deny", label: "Запрещённые блоки", help: "Тип блока или группа.", sample: "email.*\ndb.query" },
  { key: "allow", label: "Красные блоки, которые можно согласовать", help: "По умолчанию код, платежи и запись в базы и 1С личным роботам недоступны.", sample: "db.execute" },
];

export default function DesktopAdmin({ me }: { me: Me | null }) {
  const reg = usePolling(() => api<Registry>("/api/desktop/registry"), 15000);
  const pol = usePolling(() => api<Policies>("/api/desktop/policies"), 0);
  const [tab, setTab] = useState<"robots" | "policies" | "devices">("robots");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const admin = can(me, "admin");

  const act = async (path: string, method = "POST", json?: unknown) => {
    try { setErr(null); await api(path, { method, json }); reg.reload(); pol.reload(); return true; }
    catch (e) { setErr((e as Error).message); return false; }
  };
  const edit = (p?: Policy) => {
    const rules = p?.rules || pol.data!.defaults;
    setDraft({ id: p?.id, is_default: p ? p.is_default : !reg.data?.enabled, name: p?.name || (reg.data?.enabled ? "" : "Для всех"), users: (p?.users || []).join("\n"), rules,
      lists: Object.fromEntries(LISTS.map((l) => [l.key, rules[l.key].join("\n")])) });
  };
  const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const d = draft!;
    const json = { name: d.name.trim(), users: lines(d.users), rules: { ...d.rules, ...Object.fromEntries(LISTS.map((l) => [l.key, lines(d.lists[l.key])])) } };
    if (await act(d.id ? `/api/desktop/policies/${d.id}` : "/api/desktop/policies", d.id ? "PUT" : "POST", json)) setDraft(null);
  };
  const stop = (r: Row) => { const reason = prompt(`Остановить «${r.name}»? Причину увидит владелец:`, ""); if (reason) act(`/api/desktop/processes/${r.id}/stop`, "POST", { reason }); };
  const transfer = (r: Row) => { const username = prompt(`Логин нового владельца робота «${r.name}».\nНовый владелец опубликует его заново — по своим правилам:`, ""); if (username) act(`/api/desktop/processes/${r.id}/owner`, "POST", { username: username.trim() }); };
  const promote = (r: Row) => confirm(`Сделать «${r.name}» общим процессом? Он исчезнет с компьютера владельца, а менять и выкладывать его будут разработчики. Вернуть обратно нельзя.`) && act(`/api/desktop/processes/${r.id}/promote`);

  const data = reg.data;
  if (reg.error) return <div className="page"><div className="error-box">{reg.error}</div></div>;
  if (!data || !pol.data) return <div className="page muted">Загрузка…</div>;
  return (
    <div className="page wide">
      <header className="page-head"><h1>Роботы сотрудников</h1>
        {admin && data.enabled && tab === "policies" && <button onClick={() => edit()}>Правила для группы</button>}</header>
      <p className="muted lead">Сотрудники собирают роботов для себя и запускают их на своих компьютерах, а здесь видно каждого робота и действуют ваши правила. На сервер приходят только факт запуска, итог и текст ошибки с масками.</p>
      {err && <div className="error-box" onClick={() => setErr(null)}>{err}</div>}
      {!data.enabled ? (
        <div className="empty">
          <p>Личные роботы выключены. Чтобы включить, задайте правила: какие сайты, программы и папки доступны и что нужно согласовывать.</p>
          {admin ? <button onClick={() => edit()}>Задать правила и включить</button> : "Это делает администратор."}
        </div>
      ) : (
        <div className="tabs-inline narrow">
          <button className={tab === "robots" ? "on" : ""} onClick={() => setTab("robots")}>Роботы ({data.robots.length})</button>
          <button className={tab === "policies" ? "on" : ""} onClick={() => setTab("policies")}>Правила ({pol.data.policies.length})</button>
          <button className={tab === "devices" ? "on" : ""} onClick={() => setTab("devices")}>Компьютеры ({data.devices.length})</button>
        </div>
      )}
      {data.enabled && tab === "robots" && (data.robots.length === 0 ? <div className="empty">Сотрудники ещё не создали ни одного робота.</div> : (
        <table className="table">
          <thead><tr><th>Робот</th><th>Владелец</th><th>Риск</th><th>С чем работает</th><th>Состояние</th><th>Запуски</th><th>Экономия</th>{admin && <th />}</tr></thead>
          <tbody>{data.robots.map((r) => (
            <tr key={r.id}>
              <td><a href={`#/designer/${r.id}`} className="strong">{r.name}</a><div className="muted small">{r.desktop_version ? `v${r.desktop_version}` : "не опубликован"}</div></td>
              <td>{r.owner}{r.owner_active === false && <div className="small bad">учётная запись отключена</div>}</td>
              <td><RiskBadge level={r.level} allowed={!r.violations.length} /></td>
              <td className="small">{r.uses.map((u) => <span key={u} className="tag">{u}</span>)}{r.uses.length === 0 && <span className="muted">файлы и расчёты</span>}</td>
              <td className="small">{STATE[r.state]}{r.pending_version && <div><a href="#/releases">рассмотреть v{r.pending_version}</a></div>}{r.note && r.state !== "pending" && r.state !== "draft" && <div className="muted">{r.note}</div>}</td>
              <td className="small">{r.runs}{r.failed > 0 && <span className="bad"> · ошибок {r.failed}</span>}<div className="muted">{r.last_run_at ? `${fmtTime(r.last_run_at)}, ${(STATUS_LABEL[r.last_status || ""] || "").toLowerCase()}` : "не запускался"}</div></td>
              <td className="nowrap">{r.hours_saved ? `${r.hours_saved} ч` : "—"}</td>
              {admin && <td className="actions stack">
                {r.state === "stopped" ? <button className="secondary small" onClick={() => act(`/api/desktop/processes/${r.id}/resume`)}>Возобновить</button>
                  : <button className="danger small" onClick={() => stop(r)}>Остановить</button>}
                <button className="secondary small" onClick={() => transfer(r)}>Передать</button>
                <button className="secondary small" onClick={() => promote(r)}>В общие</button></td>}
            </tr>))}</tbody>
        </table>))}
      {data.enabled && tab === "policies" && (
        <div className="policies">{pol.data.policies.map((p) => (
          <section key={p.id} className="card">
            <div className="row"><b>{p.name}</b><span className="muted small">{p.is_default ? "действует на всех, для кого нет своих правил" : `для ${p.users.length ? p.users.join(", ") : "— никого —"}`}</span><span className="spacer" />
              {admin && <><button className="secondary small" onClick={() => edit(p)}>Изменить</button>
                <button className="danger small" onClick={() => confirm(p.is_default ? "Выключить личных роботов? Они перестанут запускаться на всех компьютерах после ближайшей связи с сервером. Сами роботы сохранятся." : `Удалить правила «${p.name}»? На этих сотрудников начнут действовать общие.`) && act(`/api/desktop/policies/${p.id}`, "DELETE")}>{p.is_default ? "Выключить личных роботов" : "Удалить"}</button></>}</div>
            <ul className="small">{describeRules(p.rules).map((x) => <li key={x}>{x}</li>)}<li>без связи с сервером робот работает {p.rules.grant_days} дн.</li>{p.rules.allow.length > 0 && <li>можно согласовать: {p.rules.allow.join(", ")}</li>}</ul>
            <div className="muted small">Изменил {p.updated_by}, {fmtTime(p.updated_at)}</div>
          </section>))}</div>)}
      {data.enabled && tab === "devices" && (data.devices.length === 0 ? <div className="empty">Подключённых компьютеров нет.</div> : (
        <table className="table"><thead><tr><th>Компьютер</th><th>Сотрудник</th><th>Система</th><th>GebRPA</th><th>Последняя связь</th>{admin && <th />}</tr></thead>
          <tbody>{data.devices.map((d) => (<tr key={d.id}><td className="strong">{d.hostname}</td><td>{d.username}</td><td>{d.os}</td><td>{d.version}</td><td>{fmtTime(d.last_seen)}</td>
            {admin && <td className="actions"><button className="danger small" onClick={() => confirm(`Отключить компьютер «${d.hostname}»?`) && act(`/api/desktop/devices/${d.id}`, "DELETE")}>Отключить</button></td>}</tr>))}</tbody></table>))}
      {draft && (
        <div className="modal-backdrop">
          <form className="modal wide" onSubmit={save}>
            <h3>{draft.id ? "Правила" : draft.is_default ? "Правила для всех" : "Правила для группы"}</h3>
            {draft.is_default && !draft.id && <p className="muted small">После сохранения сотрудники с ролью «Оператор» и выше смогут собирать роботов для себя. Код, платежи и запись в базы и 1С закрыты и без дополнительных настроек.</p>}
            <label className="field"><span>Название</span><input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
            {!draft.is_default && <label className="field"><span>Логины сотрудников, по одному в строке</span><textarea rows={3} value={draft.users} onChange={(e) => setDraft({ ...draft, users: e.target.value })} /></label>}
            <div className="grid2">{LISTS.map((l) => (
              <label key={l.key} className="field"><span>{l.label}</span><textarea rows={3} placeholder={l.sample} value={draft.lists[l.key]} onChange={(e) => setDraft({ ...draft, lists: { ...draft.lists, [l.key]: e.target.value } })} /><small className="muted">{l.help}</small></label>))}</div>
            <div className="grid2">
              <label className="field"><span>Согласование</span><select value={draft.rules.approval} onChange={(e) => setDraft({ ...draft, rules: { ...draft.rules, approval: e.target.value as Rules["approval"] } })}><option value="risky">только рискованные роботы</option><option value="always">каждый робот и каждая версия</option></select></label>
              {([["max_sends", "Писем и сообщений за запуск, не больше (0 — без ограничения)"], ["max_minutes", "Минут на запуск, не больше (0 — без ограничения)"], ["grant_days", "Дней работы без связи с сервером"]] as const).map(([k, label]) => (
                <label key={k} className="field"><span>{label}</span><input type="number" min={k === "grant_days" ? 1 : 0} value={draft.rules[k]} onChange={(e) => setDraft({ ...draft, rules: { ...draft.rules, [k]: Number(e.target.value) } })} /></label>))}
            </div>
            {err && <div className="error-box">{err}</div>}
            <div className="row end"><button type="button" className="secondary" onClick={() => { setDraft(null); setErr(null); }}>Отмена</button><button type="submit" disabled={!draft.name.trim()}>{draft.is_default && !draft.id ? "Включить" : "Сохранить"}</button></div>
          </form>
        </div>)}
    </div>
  );
}
