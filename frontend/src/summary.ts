import { BlockDef } from "./api";
import { showValue } from "./components";

/** Что важнее всего видеть на холсте: адрес сайта, а не марку браузера; получателя, а не SMTP-сервер. */
const MAIN: Record<string, string[]> = {
  "web.open": ["url"], "web.fill": ["selector", "value"], "web.select": ["selector", "value"], "web.press": ["key"],
  "web.scroll": ["mode"], "web.download": ["selector", "folder"], "web.upload": ["files"],
  "email.send": ["to", "subject"], "email.read": ["username", "criteria"],
  "notify.telegram": ["text"], "notify.webhook": ["url"], "max.send": ["text"], "max.wait_button": ["message"],
  "http.request": ["method", "url"], "http.soap": ["url", "action"], "onec.query": ["entity", "filter"], "onec.create": ["entity", "key"],
  "db.query": ["sql"], "db.execute": ["sql"], "ai.ask": ["prompt"], "ai.extract": ["fields"], "ai.classify": ["categories"],
  "yandex.gpt": ["prompt"], "yandex.messenger": ["text"], "yandex.tracker_issue": ["queue", "summary"],
  "desktop.set_text": ["selector", "text"], "desktop.type": ["text", "hotkey"], "desktop.activate": ["app", "window"], "desktop.scroll": ["mode"],
  "vision.fill": ["text"], "vision.type": ["text", "hotkey"], "vision.click": ["x", "y"], "vision.scroll": ["direction"],
  "core.set_variable": ["name", "value"], "core.for_each": ["collection", "item"], "core.log": ["message"], "core.python": ["code"],
  "excel.read_table": ["sheet"], "excel.write_table": ["rows", "sheet"], "excel.append_row": ["values"], "excel.read_range": ["sheet", "range"],
  "excel.save": ["path"], "files.copy": ["source", "target"], "files.move": ["source", "target"],
  "bank.validate": ["kind", "value"], "kontur.focus": ["inn"], "spark.company": ["inn"], "crypto.sign": ["file"],
  "bank.screen": ["subjects", "watchlist"], "table.compare": ["left", "right"], "table.join": ["left", "right"],
  "sbis.documents": ["type"], "sbis.download": ["doc_id"], "sbis.call": ["method"], "diadoc.documents": ["category"], "diadoc.download": ["path"],
  "s3.upload": ["bucket", "file"], "s3.download": ["bucket", "key"], "s3.list": ["bucket", "prefix"], "s3.delete": ["bucket", "key"], "s3.link": ["bucket", "key"],
  "date.now": ["format"], "process.run": ["name"], "human.task": ["title"], "queue.add": ["queue"], "queue.next": ["queue"],
};
/** Служебные настройки подключения — на холсте не нужны. */
const TECHNICAL = /^(host|port|security|connection|base_url|token|api_key|access_key|secret_key|endpoint|region|folder_id|login|username|password|model|engine|timeout|verify|encoding|headless|browser|lang)$/;

const short = (s: string, n = 60) => {
  const line = s.split("\n").find((x) => x.trim())?.trim() || "";
  return line.length > n ? line.slice(0, n) + "…" : line;
};

/** Короткое описание блока: до двух важных параметров и куда записан результат. */
export function blockSummary(def: BlockDef | undefined, params: Record<string, unknown>): { lines: { label: string; value: string }[]; result: string } {
  if (!def) return { lines: [], result: "" };
  const text = (name: string) => {
    const p = def.params.find((x) => x.name === name);
    if (!p || p.kind === "secret") return null;
    const v = params[p.name] ?? p.default;
    const value = short(p.labels?.[String(v)] || showValue(v));
    return value ? { label: p.label, value } : null;
  };
  let lines = (MAIN[def.type] || []).map(text).filter((x): x is { label: string; value: string } => !!x);
  if (!lines.length) {
    const rest = def.params.filter((p) => !TECHNICAL.test(p.name) && p.kind !== "variable" && p.kind !== "boolean");
    lines = [...rest.filter((p) => p.required), ...rest.filter((p) => !p.required && params[p.name] !== undefined && params[p.name] !== p.default)]
      .map((p) => text(p.name)).filter((x): x is { label: string; value: string } => !!x).slice(0, 1);
  }
  const out = def.params.find((p) => p.kind === "variable" && p.name === "result");
  return { lines, result: out ? String(params.result ?? out.default ?? "") : "" };
}
