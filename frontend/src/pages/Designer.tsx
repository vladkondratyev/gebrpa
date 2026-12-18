import {
  Background,
  Connection,
  Controls,
  Edge,
  Handle,
  MiniMap,
  Node,
  NodeProps,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
} from "@xyflow/react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api, BlockDef, can, Definition, fetchBlob, fmtTime, Me, ParamDef, Process } from "../api";
import { navigate } from "../App";
import { Check, CheckResult, publish, RiskBadge } from "./MyRobots";
import { DiffView, parseValue, ProcessDiff, RunDialog, showValue } from "../components";
import { PickerDialog, PickOption, renameOutput } from "./Picker";
import { categoryIcon, Icon } from "../icons";
import { blockSummary } from "../summary";
import { DebugPanel, DebugState, DebugTarget, TestCase, TestsSection } from "./DebugPanel";
import { VarInfo, VarInput, VarsCtx } from "./VarField";

type Mock = { output?: string; vars?: Record<string, unknown>; error?: string };
type BlockData = {
  blockType: string; params: Record<string, unknown>; label?: string; invalid?: boolean; mock?: Mock;
  breakpoint?: boolean; dbg?: "current" | "visited" | "failed";
};
type SelectorFix = { id: number; node_id: string; old: string; new: string; reason: string; hits: number; created_at: string };
type BlockNode = Node<BlockData, "block">;

const CatalogCtx = createContext<Record<string, BlockDef>>({});

const CATEGORY_COLORS: Record<string, string> = {
  Логика: "#6366f1",
  Web: "#0ea5e9",
  Excel: "#16a34a",
  Файлы: "#d97706",
  Desktop: "#7c3aed",
  "Vision · Citrix": "#db2777",
  "OCR · Документы": "#0d9488",
  ИИ: "#9333ea",
  Банк: "#b45309",
  Данные: "#475569",
  "Списки и словари": "#0f766e",
  "Дата и время": "#be185d",
  Интеграции: "#2563eb",
  Почта: "#0891b2",
  Уведомления: "#ca8a04",
  Очереди: "#e11d48",
  Документы: "#059669",
  ЭДО: "#0369a1",
  Яндекс: "#dc2626",
  "Яндекс · Хранилища": "#ea580c",
};

/** В палитре сначала то, с чего начинают; остальные разделы — в порядке каталога. */
const CATEGORY_ORDER = ["Логика", "Данные", "Списки и словари", "Дата и время", "Web", "Desktop", "Vision · Citrix", "Excel", "Файлы", "Почта", "Документы"];
const categoryRank = (c: string) => (CATEGORY_ORDER.indexOf(c) + 1) || 99;

let idCounter = 0;
const newId = () => `n${Date.now().toString(36)}${(idCounter++).toString(36)}`;

function edgeStyle(handle?: string | null) {
  return handle === "error"
    ? { style: { stroke: "#dc2626", strokeDasharray: "5 4" }, animated: false }
    : { style: { stroke: "#64748b" } };
}

function BlockNodeView({ data, selected }: NodeProps<BlockNode>) {
  const catalog = useContext(CatalogCtx);
  const def = catalog[data.blockType];
  const color = CATEGORY_COLORS[def?.category || ""] || "#64748b";
  const outputs = def?.outputs || [];
  const isStart = data.blockType === "core.start";
  const info = blockSummary(def, data.params);
  return (
    <div className={`block-node ${selected ? "selected" : ""} ${data.invalid ? "invalid" : ""} ${data.dbg ? "dbg-" + data.dbg : ""}`}>
      {!isStart && <Handle type="target" position={Position.Left} id="in" />}
      <div className="block-head">
        <span className="block-icon" style={{ background: `${color}1c`, color }}><Icon name={categoryIcon(def?.category)} /></span>
        <span className="block-title">{data.label || def?.title || data.blockType}</span>
        {data.breakpoint && <span className="bp-dot" title="Точка останова" />}
        {data.mock && <span className="mock-chip" title="Своя заглушка для пробного запуска">заглушка</span>}
      </div>
      <div className="block-body">
        {data.label && <div className="block-summary block-label">{def?.title}</div>}
        {info.lines.map((l) => <div key={l.label} className="block-summary" title={`${l.label}: ${l.value}`}>{l.label}: {l.value}</div>)}
        {info.result && <div className="block-summary" title="Результат попадёт в эту переменную">→ <code>{info.result}</code></div>}
      </div>
      {outputs.map((o, i) => (
        <div key={o.name}>
          {o.label && (
            <span className="handle-label" style={{ top: `${((i + 1) * 100) / (outputs.length + 1)}%` }}>
              {o.label}
            </span>
          )}
          <Handle
            type="source"
            position={Position.Right}
            id={o.name}
            style={{ top: `${((i + 1) * 100) / (outputs.length + 1)}%` }}
          />
        </div>
      ))}
      {def?.error_output && (
        <Handle type="source" position={Position.Bottom} id="error" className="error-handle" title="Ошибка" />
      )}
    </div>
  );
}

const nodeTypes = { block: BlockNodeView };

function toFlow(def: Definition): { nodes: BlockNode[]; edges: Edge[] } {
  return {
    nodes: def.nodes.map((n, i) => ({
      id: n.id,
      type: "block",
      position: n.position || { x: 80 + i * 260, y: 160 },
      data: { blockType: n.type, params: n.params || {}, label: n.label, ...(n.mock ? { mock: n.mock } : {}) },
    })),
    edges: def.edges.map((e) => ({
      id: e.id || `e-${e.source}-${e.sourceHandle || "out"}`,
      source: e.source,
      sourceHandle: e.sourceHandle || "out",
      target: e.target,
      targetHandle: "in",
      ...edgeStyle(e.sourceHandle),
    })),
  };
}

function fromFlow(nodes: BlockNode[], edges: Edge[], base: Definition): Definition {
  return {
    variables: base.variables,
    outputs: base.outputs,
    ...(base.settings && Object.keys(base.settings).length ? { settings: base.settings } : {}),
    ...(base.tests && base.tests.length ? { tests: base.tests } : {}),
    nodes: nodes.map((n) => ({
      id: n.id,
      type: n.data.blockType,
      ...(n.data.label ? { label: n.data.label } : {}),
      ...(n.data.mock ? { mock: n.data.mock } : {}),
      params: n.data.params,
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
    })),
    edges: edges.map((e) => ({ id: e.id, source: e.source, sourceHandle: e.sourceHandle || "out", target: e.target })),
  };
}

export default function Designer(props: { processId: number; focusNode: string | null; me: Me | null }) {
  return (
    <ReactFlowProvider>
      <DesignerInner {...props} />
    </ReactFlowProvider>
  );
}

function DesignerInner({ processId, focusNode, me }: { processId: number; focusNode: string | null; me: Me | null }) {
  const [catalog, setCatalog] = useState<BlockDef[]>([]);
  const [proc, setProc] = useState<Process | null>(null);
  const [meta, setMeta] = useState<Definition>({ variables: [], outputs: [], nodes: [], edges: [] });
  const [nodes, setNodes, onNodesChange] = useNodesState<BlockNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [dirty, setDirty] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [running, setRunning] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const personal = proc?.level === "personal";  // робот сотрудника: проверяется правилами и уходит на его компьютер
  const [blocked, setBlocked] = useState<Record<string, string>>({});
  const [verdict, setVerdict] = useState<{ c: Check; ask?: boolean; done?: string; fail?: string } | null>(null);
  const [comment, setComment] = useState("");
  useEffect(() => {
    if (personal) api<{ blocked: Record<string, string> }>("/api/desktop/palette").then((r) => setBlocked(r.blocked)).catch(() => {});
  }, [personal]);
  const [secretNames, setSecretNames] = useState<string[]>([]);
  const [debugOpen, setDebugOpen] = useState(false);
  const [debugState, setDebugState] = useState<DebugState | null>(null);
  const history = useRef<{ past: Snapshot[]; future: Snapshot[]; now: Snapshot | null; saved: string | null }>({ past: [], future: [], now: null, saved: null });
  const [canUndo, setCanUndo] = useState([false, false]);
  const [fixes, setFixes] = useState<SelectorFix[]>([]);
  const [fixesOpen, setFixesOpen] = useState(false);
  const [assistOpen, setAssistOpen] = useState(false);
  const [debugTarget, setDebugTarget] = useState<DebugTarget | null>(null);
  const lastVars = useRef<Record<string, unknown>>({});  // переменные последней отладки — для запуска отдельного блока
  useEffect(() => {
    if (debugState && Object.keys(debugState.variables).length) lastVars.current = debugState.variables;
  }, [debugState]);
  const loadFixes = () => api<SelectorFix[]>(`/api/selector-fixes?process_id=${processId}`).then(setFixes).catch(() => {});
  useEffect(() => {
    loadFixes();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [processId]);
  useEffect(() => {
    api<{ name: string }[]>("/api/secrets").then((l) => setSecretNames(l.map((x) => x.name))).catch(() => {});
  }, []);
  const flow = useReactFlow();
  const wrapper = useRef<HTMLDivElement>(null);
  const clipboard = useRef<{ nodes: BlockNode[]; edges: Edge[] } | null>(null);

  const byType = useMemo(() => Object.fromEntries(catalog.map((b) => [b.type, b])), [catalog]);

  useEffect(() => {
    Promise.all([api<BlockDef[]>("/api/blocks"), api<Process>(`/api/processes/${processId}`)])
      .then(([blocks, p]) => {
        setCatalog(blocks);
        setProc(p);
        const def = p.definition!;
        setMeta({ ...def, variables: def.variables || [], outputs: def.outputs || [] });
        const f = toFlow(def);
        if (focusNode) f.nodes = f.nodes.map((n) => ({ ...n, selected: n.id === focusNode }));
        setNodes(f.nodes);
        setEdges(f.edges);
        history.current = { past: [], future: [], now: null, saved: null };
        setTimeout(() => {
          const target = focusNode && f.nodes.find((n) => n.id === focusNode);
          if (target) flow.setCenter(target.position.x + 110, target.position.y + 40, { zoom: 1.2 });
          else flow.fitView({ padding: 0.2, maxZoom: 1.1 });
        }, 250);
      })
      .catch((e) => setLoadError((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [processId]);

  const markDirty = () => {
    setDirty(true);
    setStatus(null);
  };

  const onConnect = useCallback(
    (c: Connection) => {
      if (c.source === c.target) return;
      const handle = c.sourceHandle || "out";
      setEdges((eds) => [
        // из одного выхода — только одно ребро: новое заменяет старое
        ...eds.filter((e) => !(e.source === c.source && (e.sourceHandle || "out") === handle)),
        { id: `e-${c.source}-${handle}`, source: c.source, sourceHandle: handle, target: c.target, targetHandle: "in", ...edgeStyle(handle) },
      ]);
      markDirty();
    },
    [setEdges],
  );

  const addBlock = (type: string, position?: { x: number; y: number }) => {
    const def = byType[type];
    if (!def) return;
    const params: Record<string, unknown> = {};
    def.params.forEach((p) => {
      if (p.default !== null && p.default !== undefined) params[p.name] = p.default;
    });
    let pos = position;
    if (!pos) {
      const rect = wrapper.current?.getBoundingClientRect();
      pos = flow.screenToFlowPosition({
        x: (rect?.left || 0) + (rect?.width || 600) / 2 - 110,
        y: (rect?.top || 0) + (rect?.height || 400) / 2 - 40,
      });
    }
    const id = newId();
    setNodes((nds) => [
      ...nds.map((n) => ({ ...n, selected: false })),
      { id, type: "block", position: pos!, data: { blockType: type, params }, selected: true },
    ]);
    markDirty();
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    const type = e.dataTransfer.getData("application/rpa-block");
    if (type) addBlock(type, flow.screenToFlowPosition({ x: e.clientX - 110, y: e.clientY - 20 }));
  };

  /** Выбор на экране может сменить и вид блока: «Нажать элемент» ↔ «Клик по картинке» для Citrix. */
  const applyPick = (node: BlockNode, o: PickOption) => {
    const from = node.data.blockType;
    const def = byType[o.block];
    if (!def) {
      setStatus(`Блок ${o.block} не найден в каталоге — обновите страницу`);
      return;
    }
    const names = new Set(def.params.map((p) => p.name));
    const params: Record<string, unknown> = {};
    def.params.forEach((p) => { if (p.default !== null && p.default !== undefined) params[p.name] = p.default; });
    Object.entries(node.data.params).forEach(([k, v]) => {
      // «text» в «Клике по тексту» — надпись на экране, а в «Ввести в поле» — вводимый текст: не путать
      if (names.has(k) && (o.block === from || k === "timeout" || k === "result" || (k === "text" && /set_text|fill/.test(from)))) params[k] = v;
    });
    const old = node.data.params;
    if (o.block !== from) {  // двойной клик, кнопка мыши и направление прокрутки в окнах и на картинках называются по-разному
      if (names.has("button") && old.button) params.button = old.button;
      if (names.has("clicks") && old.double) params.clicks = 2;
      if (names.has("double") && Number(old.clicks) === 2) params.double = true;
      if (names.has("amount") && old.amount) params.amount = old.amount;
      if (names.has("direction") && old.mode && old.mode !== "element") params.direction = old.mode;
      if (names.has("mode") && old.direction) params.mode = old.direction;
    }
    updateNode(node.id, { blockType: o.block, params: { ...params, ...o.params }, ...(o.block === from ? {} : { mock: undefined }) });
    if (o.block !== from) {
      setEdges((eds) => eds.map((e) => e.source === node.id ? { ...e, sourceHandle: renameOutput(e.sourceHandle || "out", def.outputs.map((x) => x.name)) } : e));
      setStatus(`Блок заменён на «${def.title}»`);
    }
    markDirty();
  };

  /** Страница, на которой окажется робот перед этим блоком: ближайший «Открыть браузер» или «Перейти» выше по схеме. */
  const startPage = (id: string): { url: string; browser: string } => {
    const seen = new Set([id]);
    const queue = [id];
    let url = "";
    while (queue.length) {
      const cur = queue.shift()!;
      const n = nodes.find((x) => x.id === cur);
      if (cur !== id && n && /^web\.(open|goto)$/.test(n.data.blockType)) {
        url = url || String(n.data.params.url || "");
        if (n.data.blockType === "web.open") return { url: fillVars(url), browser: String(n.data.params.browser || "chromium") };
      }
      edges.filter((e) => e.target === cur && !seen.has(e.source)).forEach((e) => { seen.add(e.source); queue.push(e.source); });
    }
    return { url: fillVars(url), browser: "chromium" };
  };
  const fillVars = (s: string) => s.replace(/\{\{\s*([\p{L}\p{N}_]+)\s*\}\}/gu, (_, v) => showValue(meta.variables.find((x) => x.name === v)?.default));

  const definition = () => fromFlow(nodes, edges, meta);

  // ---------- отмена и повтор: снимок схемы после каждой паузы в правках
  const snapshot = (): Snapshot => {
    const def = definition();
    const info = { name: proc!.name, description: proc!.description, minutes_saved: proc!.minutes_saved };
    return { def, info, key: JSON.stringify([def, info]) };
  };
  const capture = () => {
    if (!proc) return;
    const h = history.current;
    const snap = snapshot();
    if (h.now?.key === snap.key) return;
    if (h.now) {
      h.past = [...h.past.slice(-99), h.now];
      h.future = [];
    } else h.saved = snap.key;
    h.now = snap;
    setCanUndo([h.past.length > 0, h.future.length > 0]);
  };
  useEffect(() => {
    if (!history.current.now) { capture(); return; }
    const t = window.setTimeout(capture, 350);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, edges, meta, proc]);
  const travel = (back: boolean) => {
    capture();  // правка, которую ещё не успели записать, тоже отменяется
    const h = history.current;
    const snap = back ? h.past.pop() : h.future.pop();
    if (!snap || !h.now) return;
    (back ? h.future : h.past).push(h.now);
    h.now = snap;
    const f = toFlow(snap.def);
    const marks = new Map(nodes.map((n) => [n.id, n]));
    setNodes(f.nodes.map((n) => ({ ...n, selected: marks.get(n.id)?.selected, data: { ...n.data, breakpoint: marks.get(n.id)?.data.breakpoint } })));
    setEdges(f.edges);
    setMeta(snap.def);
    setProc((p) => (p ? { ...p, ...snap.info } : p));
    setDirty(snap.key !== h.saved);
    setErrors([]);
    setStatus(null);
    setCanUndo([h.past.length > 0, h.future.length > 0]);
  };

  const save = async (): Promise<boolean> => {
    if (!proc) return false;
    const saving = snapshot().key;
    try {
      const p = await api<Process>(`/api/processes/${processId}`, {
        method: "PUT",
        json: { name: proc.name, description: proc.description, minutes_saved: proc.minutes_saved ?? 0, definition: definition() },
      });
      setProc({ ...p });
      setDirty(false);
      history.current.saved = saving;
      setStatus(`Сохранено, версия ${p.version}`);
      return true;
    } catch (e) {
      setStatus(`Ошибка сохранения: ${(e as Error).message}`);
      return false;
    }
  };

  const check = async () => {
    if (dirty && !(await save())) return;
    const r = await api<{ ok: boolean; errors: string[] }>(`/api/processes/${processId}/validate`, { method: "POST" });
    setErrors(r.errors);
    const bad = new Set(r.errors.map((e) => e.split(" ")[0]));
    setNodes((nds) => nds.map((n) => ({ ...n, data: { ...n.data, invalid: bad.has(n.id) } })));
    setStatus(r.ok ? "Ошибок не найдено" : null);
    if (personal && r.ok && proc?.can_edit) setVerdict({ c: await api<Check>(`/api/desktop/processes/${processId}/check`, { method: "POST" }) });
  };

  const publishRobot = async () => {
    if (!dirty && proc?.desktop_version === proc?.version) { setStatus("Эта версия уже на вашем компьютере"); return; }
    if (dirty && !(await save())) return;
    try {
      const c = await api<Check>(`/api/desktop/processes/${processId}/check`, { method: "POST" });
      setVerdict({ c, ask: true });
    } catch (e) { setStatus((e as Error).message); }
  };
  const confirmPublish = async () => {
    try {
      setVerdict({ c: verdict!.c, done: await publish(processId, comment) });
      const fresh = await api<Process>(`/api/processes/${processId}`);
      setProc((p) => (p ? { ...p, desktop_version: fresh.desktop_version } : p));
    }
    catch (e) { setVerdict({ c: verdict!.c, fail: (e as Error).message }); }
  };

  const run = async () => {
    if (dirty && !(await save())) return;
    setRunning(true);
  };

  /** Выполнить блок: на паузе — прямо в текущем сеансе, иначе — отдельный запуск с переменными прошлой отладки. */
  const runBlock = (id: string, only: boolean) => {
    setDebugOpen(true);
    setDebugTarget({ id, only, vars: lastVars.current, at: Date.now() });
  };

  // горячие клавиши: сохранить, отменить, вернуть, копировать, вставить
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      const inField = (e.target as HTMLElement).closest("input, textarea, select, .modal-backdrop") || document.querySelector(".modal-backdrop");
      // в русской раскладке Ctrl+Z приходит как «я» — тогда смотрим на саму клавишу
      const key = /^[a-z]$/i.test(e.key) ? e.key.toLowerCase() : e.code.replace(/^Key/, "").toLowerCase();
      if (mod && !inField && (key === "z" || key === "y")) {
        e.preventDefault();
        travel(key === "z" && !e.shiftKey);
      } else if (mod && key === "s") {
        e.preventDefault();
        save();
      } else if (mod && key === "c" && !inField && !window.getSelection()?.toString()) {
        const sel = nodes.filter((n) => n.selected);
        const ids = new Set(sel.map((n) => n.id));
        clipboard.current = { nodes: sel, edges: edges.filter((ed) => ids.has(ed.source) && ids.has(ed.target)) };
      } else if (mod && key === "v" && !inField && clipboard.current?.nodes.length) {
        const map: Record<string, string> = {};
        const copies = clipboard.current.nodes
          .filter((n) => n.data.blockType !== "core.start")
          .map((n) => {
            map[n.id] = newId();
            return { ...n, id: map[n.id], selected: true, position: { x: n.position.x + 40, y: n.position.y + 40 }, data: { ...n.data, params: structuredClone(n.data.params) } };
          });
        const copyEdges = clipboard.current.edges
          .filter((ed) => map[ed.source] && map[ed.target])
          .map((ed) => ({ ...ed, id: `e-${map[ed.source]}-${ed.sourceHandle}`, source: map[ed.source], target: map[ed.target] }));
        setNodes((nds) => [...nds.map((n) => ({ ...n, selected: false })), ...copies]);
        setEdges((eds) => [...eds, ...copyEdges]);
        clipboard.current = { nodes: copies, edges: copyEdges };
        markDirty();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  // подсветка отладки: текущий блок, пройденные, упавший
  useEffect(() => {
    const visited = new Set((debugState?.trace || []).map((t) => t.node));
    const live = debugState && (debugState.status === "running" || debugState.status === "paused");
    setNodes((nds) => nds.map((n) => {
      const dbg: BlockData["dbg"] = !debugState ? undefined
        : n.id === debugState.failed_node || (debugState.paused_error && n.id === debugState.node) ? "failed"
        : live && n.id === debugState.node ? "current"
        : visited.has(n.id) ? "visited" : undefined;
      return n.data.dbg === dbg ? n : { ...n, data: { ...n.data, dbg } };
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debugState]);

  const breakpoints = nodes.filter((n) => n.data.breakpoint).map((n) => n.id);
  const toggleBreakpoint = (id: string) =>
    setNodes((nds) => nds.map((n) => (n.id === id ? { ...n, data: { ...n.data, breakpoint: !n.data.breakpoint } } : n)));

  const applyFix = async (f: SelectorFix) => {
    if (dirty && !confirm("Есть несохранённые изменения — они будут потеряны. Применить?")) return;
    try {
      await api(`/api/selector-fixes/${f.id}/apply`, { method: "POST" });
      window.location.reload();
    } catch (e) {
      alert((e as Error).message);
    }
  };
  const dismissFix = async (f: SelectorFix) => {
    await api(`/api/selector-fixes/${f.id}/dismiss`, { method: "POST" });
    loadFixes();
  };

  const selected = nodes.filter((n) => n.selected);
  const current = selected.length === 1 ? selected[0] : null;

  const updateNode = (id: string, patch: Partial<BlockData>) => {
    setNodes((nds) => nds.map((n) => (n.id === id ? { ...n, data: { ...n.data, ...patch, invalid: false } } : n)));
    markDirty();
  };

  const knownVars = useMemo(() => {
    const s = new Set<string>(meta.variables.map((v) => v.name).filter(Boolean));
    s.add("last_error");
    nodes.forEach((n) => {
      byType[n.data.blockType]?.params.forEach((p) => {
        const v = n.data.params[p.name];
        if (p.kind === "variable" && typeof v === "string" && v) s.add(v);
      });
    });
    return [...s].sort();
  }, [nodes, meta, byType]);

  /** Переменные для кнопки «{x}»: сначала результаты блоков выше по схеме (ближайшие первыми), потом входные, потом остальные. */
  const vars = useMemo(() => {
    const depth = new Map<string, number>();
    if (current) {
      const queue = [current.id];
      const seen = new Map([[current.id, 0]]);
      while (queue.length) {
        const cur = queue.shift()!;
        edges.filter((e) => e.target === cur).forEach((e) => {
          if (!depth.has(e.source)) depth.set(e.source, seen.get(cur)! + 1);
          if (!seen.has(e.source)) { seen.set(e.source, seen.get(cur)! + 1); queue.push(e.source); }
        });
      }
    }
    const found = new Map<string, VarInfo & { rank: number }>();
    const add = (name: string, from: string, rank: number, before: boolean) => {
      const old = found.get(name);
      if (name && (!old || rank < old.rank)) found.set(name, { name, from, rank, before });
    };
    const known = new Set<string>(["last_error"]);
    meta.variables.forEach((v) => add(v.name, "входная переменная", 1000, true));
    nodes.forEach((n) => {
      const def = byType[n.data.blockType];
      const at = depth.get(n.id);
      const from = `«${n.data.label || def?.title || n.data.blockType}»`;
      const put = (name: string) => { if (n.id !== current?.id || at !== undefined) add(name, from, at ?? 2000, at !== undefined); };
      def?.params.forEach((p) => {
        const v = n.data.params[p.name];
        if (p.kind === "variable" && typeof v === "string" && v) put(v);
      });
      Object.keys(n.data.mock?.vars || {}).forEach((v) => known.add(v));
      if (n.data.blockType === "core.python") {
        const code = String(n.data.params.code || "");
        for (const m of code.matchAll(/^([\p{L}_][\p{L}\p{N}_]*)\s*(?:[-+*/|&]?=)(?!=)/gmu)) put(m[1]);
        for (const m of code.replace(/#.*$/gm, "").matchAll(/[\p{L}_][\p{L}\p{N}_]*/gu)) known.add(m[0]);
      }
      if (def?.error_output && edges.some((e) => e.source === n.id && e.sourceHandle === "error")) add("last_error", "текст последней ошибки", 1500, true);
    });
    const list = [...found.values()].sort((a, b) => a.rank - b.rank || a.name.localeCompare(b.name))
      .map(({ name, from, before }) => ({ name, from, before, sample: debugState?.variables?.[name] }));
    list.forEach((v) => known.add(v.name));
    return { list, known };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, edges, meta, byType, current?.id, debugState]);

  if (loadError) return <div className="page"><div className="error-box">{loadError}</div></div>;
  if (!proc) return <div className="page muted">Загрузка…</div>;

  return (
    <CatalogCtx.Provider value={byType}>
    <VarsCtx.Provider value={vars}>
      <div className="designer">
        <div className="designer-bar">
          <a href={personal ? "#/my" : "#/processes"} className="link" onClick={(e) => { if (dirty && !confirm("Есть несохранённые изменения. Уйти?")) e.preventDefault(); }}>
            {personal ? "← Мои роботы" : "← Процессы"}
          </a>
          <strong>{proc.name}</strong>
          <span className="muted">v{proc.version}{dirty ? " · не сохранено" : ""}</span>
          <button className="tool" disabled={!canUndo[0] && !dirty} onClick={() => travel(true)} title="Отменить (Ctrl+Z)" aria-label="Отменить"><Icon name="undo" /></button>
          <button className="tool" disabled={!canUndo[1]} onClick={() => travel(false)} title="Вернуть (Ctrl+Shift+Z)" aria-label="Вернуть"><Icon name="redo" /></button>
          <span className="spacer" />
          {status && <span className="muted">{status}</span>}
          {fixes.length > 0 && <button className="warn-chip" onClick={() => setFixesOpen(true)}>Робот исправил селекторы: {fixes.length}</button>}
          <button className="secondary" onClick={() => setAssistOpen(!assistOpen)} title="Попросите изменить процесс или объяснить, что он делает">✨ Помощник</button>
          <button className="secondary" onClick={check}>Проверить</button>
          {(!personal || can(me, "developer")) && <button className="secondary" onClick={() => setDebugOpen(!debugOpen)}>🐞 Отладка</button>}
          <button className="secondary" onClick={save} disabled={!dirty || proc.can_edit === false}>Сохранить</button>
          {personal ? proc.can_edit && <button onClick={publishRobot}>На мой компьютер</button> : <button onClick={run}>▶ Запустить</button>}
        </div>
        <div className="designer-body">
          <Palette catalog={personal ? catalog.filter((b) => !blocked[b.type]) : catalog} onAdd={(t) => addBlock(t)} />
          <div className="canvas" ref={wrapper} onDrop={onDrop} onDragOver={(e) => e.preventDefault()}>
            <ReactFlow
              onNodeDoubleClick={(_, n) => toggleBreakpoint(n.id)}
              minZoom={0.15}
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodesChange={(ch) => {
                onNodesChange(ch);
                if (ch.some((c) => c.type === "position" || c.type === "remove")) markDirty();
              }}
              onEdgesChange={(ch) => {
                onEdgesChange(ch);
                if (ch.some((c) => c.type === "remove")) markDirty();
              }}
              onConnect={onConnect}
              deleteKeyCode={["Delete", "Backspace"]}
              fitView
              snapToGrid
              snapGrid={[10, 10]}
              defaultEdgeOptions={{ type: "smoothstep" }}
            >
              <Background gap={20} />
              <Controls />
              <MiniMap pannable zoomable nodeColor={(n) => `${CATEGORY_COLORS[byType[(n.data as BlockData).blockType]?.category] || "#64748b"}99`} nodeBorderRadius={12} />
            </ReactFlow>
            {debugOpen && (
              <DebugPanel
                processId={processId}
                definition={definition}
                breakpoints={breakpoints}
                onState={setDebugState}
                target={debugTarget}
                onTarget={setDebugTarget}
                blockTitle={(id) => { const n = nodes.find((x) => x.id === id); return n ? n.data.label || byType[n.data.blockType]?.title || id : id; }}
                onClose={() => { setDebugOpen(false); setDebugTarget(null); }}
                onSaveTest={(t) => { setMeta({ ...meta, tests: [...(meta.tests || []), t] }); markDirty(); setStatus("Тест добавлен — сохраните процесс"); }}
              />
            )}
          </div>
          <aside className="inspector">
            {errors.length > 0 && (
              <div className="error-box">
                <strong>Ошибки проверки</strong>
                <ul>{errors.map((e) => <li key={e}>{e}</li>)}</ul>
              </div>
            )}
            {current ? (
              <NodeInspector
                node={current}
                def={byType[current.data.blockType]}
                onChange={(patch) => updateNode(current.id, patch)}
                onBreakpoint={() => toggleBreakpoint(current.id)}
                onPick={(o) => applyPick(current, o)}
                startPage={() => startPage(current.id)}
                onRun={(!personal || can(me, "developer")) && current.data.blockType !== "core.start" ? (only) => runBlock(current.id, only) : undefined}
                onDelete={() => {
                  setNodes((nds) => nds.filter((n) => n.id !== current.id));
                  setEdges((eds) => eds.filter((e) => e.source !== current.id && e.target !== current.id));
                  markDirty();
                }}
              />
            ) : selected.length > 1 ? (
              <p className="muted">Выбрано блоков: {selected.length}. Delete — удалить, Ctrl+C / Ctrl+V — копировать.</p>
            ) : (
              <ProcessSettings
                proc={proc}
                meta={meta}
                onChange={(p, m) => {
                  setProc(p);
                  setMeta(m);
                  markDirty();
                }}
                tests={
                  <TestsSection
                    processId={processId}
                    tests={meta.tests || []}
                    onChange={(t: TestCase[]) => { setMeta({ ...meta, tests: t }); markDirty(); }}
                    beforeRun={async () => definition()}
                  />
                }
              />
            )}
          </aside>
        </div>
        <datalist id="known-vars">{knownVars.map((v) => <option key={v} value={v} />)}</datalist>
        <datalist id="known-secrets">{secretNames.map((v) => <option key={v} value={v} />)}</datalist>
        {fixesOpen && (
          <div className="modal-backdrop" onClick={() => setFixesOpen(false)}>
            <div className="modal wide" onClick={(e) => e.stopPropagation()}>
              <h3>Самовосстановление селекторов</h3>
              <p className="muted small">Робот не нашёл элемент по старому селектору и сам подобрал новый. Проверьте и примените — появится новая версия процесса.</p>
              <table className="table compact">
                <thead><tr><th>Блок</th><th>Было → стало</th><th>Почему</th><th>Раз</th><th /></tr></thead>
                <tbody>
                  {fixes.map((f) => (
                    <tr key={f.id}>
                      <td><a href={`#/designer/${processId}?node=${f.node_id}`} onClick={() => setFixesOpen(false)}>{nodes.find((n) => n.id === f.node_id)?.data.label || f.node_id}</a></td>
                      <td className="code small"><s>{f.old}</s><br />{f.new}</td>
                      <td className="small">{f.reason}</td>
                      <td>{f.hits}</td>
                      <td className="actions">
                        <button className="small" onClick={() => applyFix(f)}>Применить</button>
                        <button className="secondary small" onClick={() => dismissFix(f)}>Отклонить</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="row end"><button className="secondary" onClick={() => setFixesOpen(false)}>Закрыть</button></div>
            </div>
          </div>
        )}
        {assistOpen && (
          <AssistPanel processId={processId} current={definition} onClose={() => setAssistOpen(false)}
            onApply={(def) => {
              setMeta({ ...def, variables: def.variables || [], outputs: def.outputs || [] });
              const f = toFlow(def);
              setNodes(f.nodes);
              setEdges(f.edges);
              markDirty();
              setStatus("Схема изменена помощником — проверьте и сохраните");
              setTimeout(() => flow.fitView({ padding: 0.2, maxZoom: 1.1 }), 100);
            }} />
        )}
        {verdict && (
          <div className="modal-backdrop" onClick={() => setVerdict(null)}>
            <div className="modal" onClick={(e) => e.stopPropagation()}>
              <h3>{verdict.done ? "Готово" : "Проверка робота"} <RiskBadge level={verdict.c.level} allowed={!verdict.c.violations.length} /></h3>
              {verdict.done ? <p>{verdict.done} <a href="#/my">К моим роботам</a></p> : <CheckResult c={verdict.c} />}
              {verdict.fail && <div className="error-box">{verdict.fail}</div>}
              {verdict.ask && !verdict.c.violations.length && !verdict.c.errors.length && verdict.c.approval &&
                <label className="field"><span>Зачем нужен робот — это прочитает согласующий</span><textarea rows={2} value={comment} onChange={(e) => setComment(e.target.value)} /></label>}
              <div className="row end">
                <button className="secondary" onClick={() => setVerdict(null)}>Закрыть</button>
                {verdict.ask && !verdict.c.violations.length && !verdict.c.errors.length &&
                  <button onClick={confirmPublish}>{verdict.c.approval ? "Отправить на согласование" : "Опубликовать"}</button>}
              </div>
            </div>
          </div>
        )}
        {running && (
          <RunDialog
            processId={processId}
            definition={definition()}
            envs={{ dev: proc.version, test: proc.test_version, prod: proc.prod_version }}
            defaultEnv="dev"
            onClose={() => setRunning(false)}
            onStarted={(job) => navigate(`/jobs/${job.id}`)}
          />
        )}
      </div>
    </VarsCtx.Provider>
    </CatalogCtx.Provider>
  );
}

type AssistMsg = { role: "user" | "assistant"; text: string; definition?: Definition | null;
  changes?: { added: string[]; removed: string[]; changed: string[]; edges_changed: number } | null; errors?: string[]; applied?: boolean };

function AssistPanel({ processId, current, onApply, onClose }: { processId: number; current: () => Definition;
  onApply: (d: Definition) => void; onClose: () => void }) {
  const [msgs, setMsgs] = useState<AssistMsg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    const message = text.trim();
    if (!message) return;
    const history = msgs.map((m) => ({ role: m.role, text: m.text }));
    setMsgs((m) => [...m, { role: "user", text: message }]);
    setText("");
    setBusy(true);
    try {
      const r = await api<{ reply: string; definition: Definition | null; changes: AssistMsg["changes"]; errors: string[] }>(
        `/api/processes/${processId}/assist`, { method: "POST", json: { message, definition: current(), history } });
      setMsgs((m) => [...m, { role: "assistant", text: r.reply || "Готово.", definition: r.definition, changes: r.changes, errors: r.errors }]);
    } catch (e) {
      setMsgs((m) => [...m, { role: "assistant", text: "Ошибка: " + (e as Error).message }]);
    } finally { setBusy(false); }
  };
  const apply = (i: number) => {
    const d = msgs[i].definition;
    if (!d) return;
    onApply(d);
    setMsgs((m) => m.map((x, j) => (j === i ? { ...x, applied: true } : x)));
  };
  return (
    <div className="assist">
      <div className="assist-head"><b>✨ Помощник</b><span className="spacer" /><button className="secondary small" onClick={onClose}>Закрыть</button></div>
      <div className="assist-log">
        {msgs.length === 0 && <div className="muted small">Например: «добавь проверку ИНН перед созданием документа», «при ошибке отправь письмо ответственному», «объясни, что делает процесс», «почему упал последний запуск?». Изменения применяются к схеме только по кнопке; сохранить — как обычно.</div>}
        {msgs.map((m, i) => (
          <div key={i} className={"assist-msg " + m.role}>
            <div>{m.text}</div>
            {m.changes && (
              <div className="small muted assist-changes">
                {m.changes.added.length > 0 && <div>+ {m.changes.added.join(", ")}</div>}
                {m.changes.removed.length > 0 && <div>− {m.changes.removed.join(", ")}</div>}
                {m.changes.changed.length > 0 && <div>✎ {m.changes.changed.join(", ")}</div>}
                {m.changes.edges_changed > 0 && <div>связей изменено: {m.changes.edges_changed}</div>}
              </div>
            )}
            {m.errors && m.errors.length > 0 && <div className="small neg">Проверка: {m.errors.slice(0, 3).join("; ")}</div>}
            {m.definition && <button className="small" disabled={m.applied} onClick={() => apply(i)}>{m.applied ? "Применено" : "Применить к схеме"}</button>}
          </div>
        ))}
        {busy && <div className="muted small">Модель думает…</div>}
      </div>
      <div className="assist-input">
        <textarea rows={2} value={text} placeholder="Что изменить или объяснить?" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) send(); }} />
        <button onClick={send} disabled={busy || !text.trim()}>Отправить</button>
      </div>
    </div>
  );
}

function Palette({ catalog, onAdd }: { catalog: BlockDef[]; onAdd: (type: string) => void }) {
  const [q, setQ] = useState("");
  const [closed, setClosed] = useState<string[]>(() => {
    try { return JSON.parse(localStorage.getItem("palette-closed") || "[]"); } catch { return []; }
  });
  const toggle = (cat: string) => {
    const next = closed.includes(cat) ? closed.filter((c) => c !== cat) : [...closed, cat];
    setClosed(next);
    try { localStorage.setItem("palette-closed", JSON.stringify(next)); } catch { /* приватный режим: просто не запомним */ }
  };
  const groups = useMemo(() => {
    const s = q.trim().toLowerCase();
    const out: Record<string, BlockDef[]> = {};
    catalog
      .filter((b) => b.type !== "core.start")
      .filter((b) => !s || b.title.toLowerCase().includes(s) || b.type.includes(s) || b.description.toLowerCase().includes(s))
      .forEach((b) => (out[b.category] = [...(out[b.category] || []), b]));
    return out;
  }, [catalog, q]);
  return (
    <aside className="palette">
      <input placeholder="Поиск блока…" value={q} onChange={(e) => setQ(e.target.value)} />
      {Object.entries(groups).sort((a, b) => categoryRank(a[0]) - categoryRank(b[0])).map(([cat, blocks]) => (
        <div key={cat} className="palette-group">
          <button type="button" className="palette-cat" style={{ color: CATEGORY_COLORS[cat] }} onClick={() => toggle(cat)} aria-expanded={!!q || !closed.includes(cat)}>
            {!q && closed.includes(cat) ? "▸" : "▾"} {cat} <span className="muted">{blocks.length}</span>
          </button>
          {(q || !closed.includes(cat)) && blocks.map((b) => (
            <div
              key={b.type}
              className="palette-item"
              draggable
              title={b.description || b.type}
              onDragStart={(e) => e.dataTransfer.setData("application/rpa-block", b.type)}
              onDoubleClick={() => onAdd(b.type)}
            >
              <span style={{ color: CATEGORY_COLORS[cat] }}><Icon name={categoryIcon(cat)} size={15} /></span>
              {b.title}
            </div>
          ))}
        </div>
      ))}
      {Object.keys(groups).length === 0 && <p className="muted small">Ничего не нашлось. Попробуйте короче: «клик», «дата», «список».</p>}
      <p className="muted small">Перетащите блок на холст или дважды щёлкните.</p>
    </aside>
  );
}

function NodeInspector({
  node,
  def,
  onChange,
  onDelete,
  onBreakpoint,
  onPick,
  startPage,
  onRun,
}: {
  node: BlockNode;
  def?: BlockDef;
  onChange: (patch: Partial<BlockData>) => void;
  onDelete: () => void;
  onBreakpoint: () => void;
  onPick: (o: PickOption) => void;
  startPage: () => { url: string; browser: string };
  onRun?: (only: boolean) => void;
}) {
  const [picking, setPicking] = useState(false);
  useEffect(() => setPicking(false), [node.id]);
  if (!def) return <div className="error-box">Неизвестный блок {node.data.blockType}</div>;
  const setParam = (name: string, value: unknown) => onChange({ params: { ...node.data.params, [name]: value } });
  return (
    <div className="inspector-form">
      <h3>{def.title}</h3>
      {def.description && <p className="muted small">{def.description}</p>}
      {onRun && (
        <div className="run-block">
          <button className="secondary small" onClick={() => onRun(true)} title="Выполнить только этот блок — с переменными последней отладки">▶ Только этот блок</button>
          <button className="secondary small" onClick={() => onRun(false)} title="Начать с этого блока и идти дальше по схеме">▶ Отсюда</button>
        </div>
      )}
      <label className="field">
        <span>Подпись на холсте</span>
        <input value={node.data.label || ""} placeholder="необязательно" onChange={(e) => onChange({ label: e.target.value })} />
      </label>
      {def.params.map((p) => (
        <ParamField key={p.name} p={p} value={node.data.params[p.name]} onChange={(v) => setParam(p.name, v)}
                    onPick={p.picker && (p.picker !== "region" || def.type === "vision.ocr") ? () => setPicking(true) : undefined} pickTitle={def.type.startsWith("web.") ? "🎯 Указать на странице" : "🎯 Указать на экране"} />
      ))}
      {picking && (
        <PickerDialog block={def.type} page={startPage()} onClose={() => setPicking(false)}
                      onApply={(o) => { onPick(o); setPicking(false); }} />
      )}
      {def.error_output && (
        <p className="muted small">
          Красная точка снизу — ветка «ошибка»: если её подключить, сбой блока не остановит процесс, текст ошибки будет в
          переменной <code>last_error</code>.
        </p>
      )}
      <label className="field checkbox">
        <input type="checkbox" checked={!!node.data.breakpoint} onChange={onBreakpoint} />
        <span>Точка останова при отладке <small className="muted">(или двойной щелчок по блоку)</small></span>
      </label>
      <MockEditor def={def} mock={node.data.mock} onChange={(mock) => onChange({ mock })} />
      <div className="muted small">id: {node.id} · {def.type}</div>
      {node.data.blockType !== "core.start" && (
        <button className="danger small" onClick={onDelete}>Удалить блок</button>
      )}
    </div>
  );
}

function ParamField({ p, value, onChange, onPick, pickTitle }: { p: ParamDef; value: unknown; onChange: (v: unknown) => void; onPick?: () => void; pickTitle?: string }) {
  const label = (
    <span>
      {p.label}
      {p.required && <b className="req"> *</b>}
    </span>
  );
  const v = value ?? "";
  let input;
  if (onPick) {
    const embedded = String(v).startsWith("data:image/");
    return (
      <div className="field">
        {label}
        {embedded ? (
          <div className="pick-sample">
            <img src={String(v)} alt="Образец с экрана" />
            <button className="secondary small" onClick={() => onChange("")}>Убрать</button>
          </div>
        ) : p.picker === "element" ? (
          <textarea className="code" rows={2} spellCheck={false} aria-label={p.label} value={String(v)} onChange={(e) => onChange(e.target.value.replace(/\n/g, " "))} />
        ) : (
          <input aria-label={p.label} value={String(v)} onChange={(e) => onChange(e.target.value)} />
        )}
        <button className="secondary small pick-button" onClick={onPick}>{pickTitle}</button>
        {p.help && <small className="muted">{p.help}</small>}
      </div>
    );
  }
  switch (p.kind) {
    case "boolean":
      return (
        <label className="field checkbox">
          <input type="checkbox" checked={value === true || value === "true"} onChange={(e) => onChange(e.target.checked)} />
          {label}
        </label>
      );
    case "select":
      input = (
        <select value={String(v)} onChange={(e) => onChange(e.target.value)}>
          {(p.options || []).map((o) => <option key={o} value={o}>{p.labels?.[o] || o}</option>)}
        </select>
      );
      break;
    case "secret":
      input = <input list="known-secrets" placeholder="имя секрета" value={String(v)} onChange={(e) => onChange(e.target.value.trim())} />;
      break;
    case "variable":
      input = <input list="known-vars" value={String(v)} onChange={(e) => onChange(e.target.value.replace(/[^\p{L}\p{N}_]/gu, ""))} />;
      break;
    default: {
      const code = p.kind === "code";
      return (
        <VarInput label={label} title={p.label} value={String(v)} onChange={onChange} help={p.help} suggest={p.suggest}
                  mode={code && p.name === "code" ? "code" : p.kind === "expression" ? "expression" : "template"}
                  rows={code ? (p.name === "code" ? 12 : 3) : p.kind === "text" || p.kind === "lines" ? 4 : undefined}
                  className={code || p.kind === "expression" ? "code" : ""}
                  extraNames={code ? ["item", "number"] : undefined} />
      );
    }
  }
  return (
    <label className="field">
      {label}
      {input}
      {p.kind === "variable" && v && <small className="muted">Дальше в процессе: <code>{`{{ ${v} }}`}</code> — или кнопка «{"{x}"}» у поля.</small>}
      {p.help && <small className="muted">{p.help}</small>}
    </label>
  );
}

function MockEditor({ def, mock, onChange }: { def: BlockDef; mock?: Mock; onChange: (m: Mock | undefined) => void }) {
  const [open, setOpen] = useState(!!mock);
  const [vars, setVars] = useState(mock?.vars ? JSON.stringify(mock.vars) : "");
  const [bad, setBad] = useState(false);
  if (def.type === "core.start" || def.type === "core.end") return null;
  const outputs = [...def.outputs.map((o) => o.name), ...(def.error_output ? ["error"] : [])];
  if (!open)
    return <button className="link small" onClick={() => setOpen(true)}>+ Заглушка для пробного запуска</button>;
  const set = (patch: Partial<Mock>) => {
    const next = { ...(mock || {}), ...patch };
    Object.keys(next).forEach((k) => (next as Record<string, unknown>)[k] === undefined && delete (next as Record<string, unknown>)[k]);
    onChange(next);
  };
  return (
    <fieldset className="mock-box">
      <legend>Заглушка (пробный запуск и тесты)</legend>
      <label className="field">
        <span>Выход</span>
        <select value={mock?.error ? "error" : mock?.output || ""} onChange={(e) => e.target.value === "error"
          ? set({ error: mock?.error || "Имитация сбоя", output: undefined })
          : set({ output: e.target.value || undefined, error: undefined })}>
          <option value="">по умолчанию</option>
          {outputs.map((o) => <option key={o} value={o}>{o === "error" ? "ошибка" : o}</option>)}
        </select>
      </label>
      {mock?.error !== undefined && (
        <label className="field"><span>Текст ошибки</span><input value={mock.error} onChange={(e) => set({ error: e.target.value })} /></label>
      )}
      <label className="field">
        <span>Переменные (JSON)</span>
        <textarea className={`code ${bad ? "invalid" : ""}`} rows={3} value={vars} placeholder='{"ответ": {"status": 200, "json": {"ok": true}}}'
          onChange={(e) => {
            setVars(e.target.value);
            if (!e.target.value.trim()) { setBad(false); set({ vars: undefined }); return; }
            try {
              const v = JSON.parse(e.target.value);
              setBad(false);
              set({ vars: v });
            } catch {
              setBad(true);
            }
          }} />
      </label>
      <button className="link small" onClick={() => { onChange(undefined); setVars(""); setOpen(false); }}>убрать заглушку</button>
    </fieldset>
  );
}

function ProcessSettings({ proc, meta, onChange, tests }: { proc: Process; meta: Definition; onChange: (p: Process, m: Definition) => void; tests: React.ReactNode }) {
  const vars = meta.variables;
  const setVars = (v: Definition["variables"]) => onChange(proc, { ...meta, variables: v });
  return (
    <div className="inspector-form">
      <h3>Процесс</h3>
      <label className="field">
        <span>Название</span>
        <input value={proc.name} onChange={(e) => onChange({ ...proc, name: e.target.value }, meta)} />
      </label>
      <label className="field">
        <span>Описание</span>
        <textarea rows={3} value={proc.description} onChange={(e) => onChange({ ...proc, description: e.target.value }, meta)} />
      </label>
      <label className="field">
        <span>Экономия ручного труда за запуск, минут</span>
        <input inputMode="numeric" value={String(proc.minutes_saved ?? 0)} onChange={(e) => onChange({ ...proc, minutes_saved: Number(e.target.value.replace(/\D/g, "")) || 0 }, meta)} />
        <small className="muted">Для аналитики: сколько времени сотрудник тратил на это вручную.</small>
      </label>
      <h4>Входные переменные</h4>
      <p className="muted small">Значения по умолчанию; при запуске их можно переопределить. Значение — текст или JSON (числа, списки).</p>
      {vars.map((v, i) => (
        <div className="row var-row" key={i}>
          <input placeholder="имя" value={v.name} onChange={(e) => setVars(vars.map((x, j) => (j === i ? { ...x, name: e.target.value.replace(/[^\p{L}\p{N}_]/gu, "") } : x)))} />
          <input placeholder="по умолчанию" value={showValue(v.default)} onChange={(e) => setVars(vars.map((x, j) => (j === i ? { ...x, default: parseValue(e.target.value) } : x)))} />
          <button className="link" title="Удалить" onClick={() => setVars(vars.filter((_, j) => j !== i))}>✕</button>
        </div>
      ))}
      <button className="secondary small" onClick={() => setVars([...vars, { name: "", default: "" }])}>+ Переменная</button>
      <label className="field">
        <span>Выходные переменные</span>
        <input
          placeholder="через запятую"
          value={meta.outputs.join(", ")}
          onChange={(e) => onChange(proc, { ...meta, outputs: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })}
        />
        <small className="muted">Их значения попадут в итог запуска.</small>
      </label>
      <h4>Надёжность</h4>
      <label className="field checkbox">
        <input type="checkbox" checked={!!meta.settings?.self_healing}
               onChange={(e) => onChange(proc, { ...meta, settings: { ...meta.settings, self_healing: e.target.checked } })} />
        <span>Самовосстановление селекторов</span>
      </label>
      <p className="muted small">
        Если элемент на странице или в окне не найден, робот подберёт похожий (по id, имени, тексту и подписи блока, при
        необходимости — с помощью модели ИИ), продолжит работу и предложит исправление здесь, в дизайнере.
      </p>
      <label className="field">
        <span>Видеозапись запусков</span>
        <select value={meta.settings?.record_video || "off"}
                onChange={(e) => onChange(proc, { ...meta, settings: { ...meta.settings, record_video: e.target.value as "off" | "on_failure" | "always" } })}>
          <option value="off">не записывать</option>
          <option value="on_failure">только неудачные запуски</option>
          <option value="always">все запуски</option>
        </select>
      </label>
      {(meta.settings?.record_video || "off") !== "off" && (
        <label className="field checkbox">
          <input type="checkbox" checked={!!meta.settings?.record_screen}
                 onChange={(e) => onChange(proc, { ...meta, settings: { ...meta.settings, record_screen: e.target.checked } })} />
          <span>Записывать весь экран (окна, Citrix, RDP)</span>
        </label>
      )}
      <p className="muted small">
        Браузер робота записывается всегда, когда запись включена; экран — через ffmpeg на машине робота.
        Видео появится в карточке запуска.
      </p>
      {tests}
      <Versions proc={proc} />
      <h4>Подсказки</h4>
      <ul className="muted small hints">
        <li>Пароли и ключи — в разделе «Секреты»: <code>{"{{ secret('имя') }}"}</code>, в журнале они скрываются.</li>
        <li>Результат блока попадает в переменную из поля «Записать в». Чтобы вставить её в другой блок, нажмите «{"{x}"}» у поля или наберите <code>{"{{"}</code>.</li>
        <li>В любом текстовом поле можно считать: <code>{"{{ row['Сумма'] * 2 }}"}</code>.</li>
        <li>Выход «Тело» цикла можно не замыкать: в конце ветки выполнение вернётся в цикл.</li>
        <li>Ctrl+Z — отменить, Ctrl+Shift+Z — вернуть, Ctrl+S — сохранить, Ctrl+C / Ctrl+V — копировать блоки, Delete — удалить.</li>
      </ul>
    </div>
  );
}

type Snapshot = { key: string; def: Definition; info: { name: string; description: string; minutes_saved?: number } };

type VersionInfo = { version: number; author: string; created_at: string; blocks: number };

type Envs = { dev: number; test: number | null; prod: number | null; four_eyes: { test: boolean; prod: boolean };
  pending: { id: number; env: string; version: number; requested_by: string; comment: string }[] };

function Versions({ proc }: { proc: Process }) {
  const [list, setList] = useState<VersionInfo[] | null>(null);
  const [envs, setEnvs] = useState<Envs | null>(null);
  const [diff, setDiff] = useState<{ a: number; b: number; d: ProcessDiff } | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => {
    api<VersionInfo[]>(`/api/processes/${proc.id}/versions`).then(setList).catch(() => setList([]));
    api<Envs>(`/api/processes/${proc.id}/environments`).then(setEnvs).catch(() => setEnvs(null));
  };
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [proc.version]);
  const restore = async (v: number) => {
    if (!confirm(`Вернуть процесс к версии ${v}? Текущая версия сохранится в истории.`)) return;
    await api(`/api/processes/${proc.id}/versions/${v}/restore`, { method: "POST" });
    window.location.reload();
  };
  const compare = async (a: number, b: number) => {
    try { setDiff({ a, b, d: await api<ProcessDiff>(`/api/processes/${proc.id}/diff?a=${a}&b=${b}`) }); }
    catch (e) { setMsg((e as Error).message); }
  };
  const release = async (env: "test" | "prod") => {
    const version = env === "test" ? proc.version : (envs?.test || proc.version);
    const comment = prompt(`Выложить v${version} в ${env === "test" ? "тест" : "прод"}. Комментарий (что изменилось):`, "");
    if (comment === null) return;
    try {
      const r = await api<{ status: string }>(`/api/processes/${proc.id}/releases`, { method: "POST", json: { env, version, comment } });
      setMsg(r.status === "pending" ? "Заявка создана — её подтверждает другой разработчик в разделе «Выкладка»." : `v${version} выложена в ${env === "test" ? "тест" : "прод"}.`);
      load();
    } catch (e) { setMsg((e as Error).message); }
  };
  const exportJson = async () => {
    const url = await fetchBlob(`/api/processes/${proc.id}/export`);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${proc.name}.json`;
    a.click();
  };
  const badges = (v: number) => (
    <>{envs?.test === v && <span className="env-badge env-test">тест</span>}{envs?.prod === v && <span className="env-badge env-prod">прод</span>}</>
  );
  return (
    <>
      {proc.level !== "personal" && <h4>Окружения</h4>}
      {envs && proc.level !== "personal" && (
        <div className="envs small">
          <div>Разработка: <b>v{envs.dev}</b> · тест: <b>{envs.test ? `v${envs.test}` : "—"}</b> · прод: <b>{envs.prod ? `v${envs.prod}` : "—"}</b></div>
          {envs.pending.map((r) => (
            <div key={r.id} className="muted">⏳ заявка: v{r.version} → {r.env === "prod" ? "прод" : "тест"} ({r.requested_by}) — <a href="#/releases">рассмотреть</a></div>
          ))}
          <div className="row">
            <button className="secondary small" disabled={envs.test === proc.version} onClick={() => release("test")}>В тест v{proc.version}</button>
            <button className="small" disabled={!(envs.test || proc.version) || envs.prod === (envs.test || proc.version)} onClick={() => release("prod")}>
              В прод v{envs.test || proc.version}{envs.four_eyes.prod ? " (с подтверждением)" : ""}
            </button>
          </div>
          {envs.prod && envs.prod !== proc.version && <button className="link small" onClick={() => compare(envs.prod!, proc.version)}>что изменилось с прода (v{envs.prod} → v{proc.version})</button>}
          <div className="muted">Расписания, очереди, триггеры и API запускают версию из прода, если она есть.</div>
        </div>
      )}
      {msg && <div className="info-box small">{msg}</div>}
      <h4>Версии</h4>
      <div className="versions">
        {(list || []).slice(0, 8).map((v) => (
          <div key={v.version} className="row small">
            <b>v{v.version}</b>{badges(v.version)}
            <span className="muted">{fmtTime(v.created_at)} · {v.author || "—"}</span>
            <span className="spacer" />
            {v.version !== proc.version && <button className="link small" onClick={() => compare(v.version, proc.version)}>сравнить</button>}
            {v.version !== proc.version && <button className="link small" onClick={() => restore(v.version)}>вернуть</button>}
          </div>
        ))}
      </div>
      <button className="secondary small" onClick={exportJson}>⬇ Экспорт JSON</button>
      {diff && (
        <div className="modal-backdrop" onClick={() => setDiff(null)}>
          <div className="modal wide" onClick={(e) => e.stopPropagation()}>
            <h3>Что изменилось: v{diff.a} → v{diff.b}</h3>
            <DiffView d={diff.d} />
            <div className="row end"><button className="secondary" onClick={() => setDiff(null)}>Закрыть</button></div>
          </div>
        </div>
      )}
    </>
  );
}
