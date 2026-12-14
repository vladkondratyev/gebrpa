import { createContext, useContext, useId, useRef, useState } from "react";
import { showValue } from "../components";

/** Переменная процесса: откуда взялась и видна ли выше по схеме от выбранного блока. */
export type VarInfo = { name: string; from: string; before: boolean; sample?: unknown };
type Vars = { list: VarInfo[]; known: Set<string> };
export const VarsCtx = createContext<Vars>({ list: [], known: new Set() });

/** template — текст с {{ … }}; expression — выражение целиком; code — Python, имена без скобок. */
export type FieldMode = "template" | "expression" | "code";

const NAME = "[\\p{L}_][\\p{L}\\p{N}_]*";
const BUILTIN = new Set(("now today datetime json math os re secret str int float len sum min max round abs sorted list dict set tuple bool range " +
  "enumerate zip map filter any all reversed isinstance type repr print format next iter not True False None if else for in and or lambda").split(" "));

const TYPING = /\{\{\s*([\p{L}\p{N}_]*)$/u;

const SNIPPETS: { title: string; expr: string }[] = [
  { title: "Сегодня, 31.12.2026", expr: "today().strftime('%d.%m.%Y')" },
  { title: "Сейчас, 18:30", expr: "now().strftime('%H:%M')" },
  { title: "Поле строки или словаря", expr: "row['Сумма']" },
  { title: "Сколько элементов в списке", expr: "len(rows)" },
  { title: "Пароль из «Секретов»", expr: "secret('имя')" },
];

/** Имена из {{ имя… }}, которых в процессе не видно: чаще всего опечатка. */
export function unknownVars(text: string, known: Set<string>): string[] {
  const out = new Set<string>();
  for (const m of text.matchAll(/\{\{(.+?)\}\}/gsu)) {
    const name = m[1].trim().match(new RegExp(`^(${NAME})\\s*(?:$|[.\\[])`, "u"))?.[1];
    if (name && !known.has(name) && !BUILTIN.has(name)) out.add(name);
  }
  return [...out];
}

/** Поле ввода с кнопкой «Вставить переменную». Список открывается и сам — если набрать {{. */
export function VarInput({ label, title, value, onChange, mode, rows, className, help, extraNames, suggest, children }: {
  label: React.ReactNode; title: string; value: string; onChange: (v: string) => void; mode: FieldMode; rows?: number;
  className?: string; help?: string; extraNames?: string[]; suggest?: string[] | null; children?: React.ReactNode;
}) {
  const { list, known } = useContext(VarsCtx);
  const ref = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [byTyping, setTyped] = useState(false);  // список открылся сам, пока набирали {{
  const id = useId();

  const s = q.trim().toLowerCase();
  const shown = list.filter((v) => !s || v.name.toLowerCase().includes(s) || v.from.toLowerCase().includes(s));

  const insert = (expr: string) => {
    const el = ref.current;
    const focused = el && el.selectionStart !== null;
    const from = focused ? el.selectionStart! : value.length;
    const to = focused ? el.selectionEnd! : value.length;
    let before = value.slice(0, from);
    let after = value.slice(to);
    let text = expr;
    if (mode === "template") {
      const opened = before.match(TYPING);  // {{ и начало имени уже набрали руками
      if (opened) {
        before = before.slice(0, before.length - opened[0].length);
        after = after.replace(/^\s*\}\}/, "");
        text = `{{ ${expr} }}`;
      } else if (before.lastIndexOf("{{") <= before.lastIndexOf("}}")) text = `{{ ${expr} }}`;  // курсор не внутри {{ … }}
    }
    onChange(before + text + after);
    setOpen(false);
    setQ("");
    setTyped(false);
    const pos = before.length + text.length;
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(pos, pos); });
  };

  const change = (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    const t = e.target;
    const typed = t.value.slice(0, t.selectionStart ?? t.value.length);
    if (mode === "template") {
      const typing = t.value.length > value.length ? typed.match(TYPING) : null;
      if (typing) { setOpen(true); setQ(typing[1]); setTyped(true); }
      else if (byTyping) { setOpen(false); setQ(""); setTyped(false); }
    }
    onChange(t.value);
  };
  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement | HTMLInputElement>) => {
    if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); }
    if (e.key === "Enter" && open && byTyping && q && shown.length) {
      e.preventDefault();
      insert(shown[0].name);
      return;
    }
    if (mode === "code" && rows && e.key === "Tab") {
      e.preventDefault();
      const t = e.currentTarget;
      const s = t.selectionStart ?? 0;
      onChange(t.value.slice(0, s) + "    " + t.value.slice(t.selectionEnd ?? s));
      requestAnimationFrame(() => t.setSelectionRange(s + 4, s + 4));
    }
  };

  const bare = mode === "template" && list.find((v) => v.name === value.trim());
  const missing = mode === "template" ? unknownVars(value, new Set([...known, ...(extraNames || [])])) : [];
  const common = { ref, id, className, value, title, spellCheck: mode === "template", onChange: change, onKeyDown };
  return (
    <div className="field">
      <div className="var-head">
        <label htmlFor={id}>{label}</label>
        <button type="button" className="var-button" onClick={() => { setOpen(!open); setQ(""); setTyped(false); }} aria-expanded={open}
                title="Вставить значение переменной: результат другого блока, входные данные, сегодняшнюю дату">
          {"{x}"}<span> вставить переменную</span>
        </button>
      </div>
      {rows ? <textarea {...common} rows={rows} /> : <input {...common} list={suggest?.length ? id + "-s" : undefined} />}
      {suggest && suggest.length > 0 && <datalist id={id + "-s"}>{suggest.map((x) => <option key={x} value={x} />)}</datalist>}
      {open && (
        <div className="var-list">
          {list.length > 6 && !byTyping && <input autoFocus placeholder="Найти переменную…" value={q} onChange={(e) => setQ(e.target.value)} />}
          {list.length === 0 && (
            <p className="muted small">Переменных пока нет. Их создают блоки (поле «Записать в») и раздел «Входные переменные» — щёлкните по пустому месту холста.</p>
          )}
          {list.length > 0 && shown.length === 0 && <p className="muted small">Нет переменной, похожей на «{q}».</p>}
          {shown.map((v) => (
            <div key={v.name} className={v.before ? "" : "var-later"}>
              <button type="button" className="var-item" onClick={() => insert(v.name)}>
                <b>{v.name}</b>
                <span className="muted small">{v.from}{v.before ? "" : " · заполнится позже этого блока"}</span>
                {v.sample !== undefined && <code>{showValue(v.sample).slice(0, 70) || "пусто"}</code>}
              </button>
              {fieldsOf(v.sample).map((k) => (
                <button type="button" key={k} className="var-key" onClick={() => insert(`${v.name}['${k.replace(/'/g, "\\'")}']`)}>{k}</button>
              ))}
            </div>
          ))}
          {!s && (
            <>
              <div className="var-sub">Готовые выражения</div>
              {SNIPPETS.map((x) => (
                <button type="button" key={x.title} className="var-item" onClick={() => insert(x.expr)}>
                  <span>{x.title}</span><code>{x.expr}</code>
                </button>
              ))}
            </>
          )}
        </div>
      )}
      {bare && (
        <small className="var-hint">
          Сейчас здесь просто слово «{bare.name}».{" "}
          <button type="button" className="link small" onClick={() => onChange(`{{ ${bare.name} }}`)}>Подставить значение переменной</button>
        </small>
      )}
      {missing.length > 0 && (
        <small className="var-hint">Переменной «{missing.join("», «")}» в процессе не видно. Проверьте имя — или она придёт при запуске.</small>
      )}
      {help && <small className="muted">{help}</small>}
      {children}
    </div>
  );
}

/** Поля словаря из последней отладки — чтобы вставить data['ИНН'] щелчком. */
function fieldsOf(v: unknown): string[] {
  return v && typeof v === "object" && !Array.isArray(v) ? Object.keys(v).slice(0, 12) : [];
}
