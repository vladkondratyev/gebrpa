/** Единый набор значков: контурные, 24×24, цвет берут у текста. */
const PATHS: Record<string, string> = {
  logic: "M12 3.5l4.5 4.5L12 12.5 7.5 8zM12 12.5V16M6 20.5v-2.5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v2.5",
  web: "M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18",
  table: "M4 5h16v14H4zM4 10h16M4 14.5h16M10 5v14",
  folder: "M3 7a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z",
  window: "M4 5h16v14H4zM4 9h16M7 7h.01",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12M12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5",
  scan: "M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M8 9h8M8 12h8M8 15h5",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16v4M17 18h4",
  bank: "M3 9l9-5 9 5zM5 9v8M9.5 9v8M14.5 9v8M19 9v8M3 20h18",
  data: "M12 3.5c4.4 0 8 1.3 8 3s-3.6 3-8 3-8-1.3-8-3 3.6-3 8-3M4 6.5v11c0 1.7 3.6 3 8 3s8-1.3 8-3v-11M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  list: "M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01",
  clock: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17M12 7.5V12l3 2",
  plug: "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4",
  mail: "M3.5 6h17v12h-17zM3.5 7l8.5 6 8.5-6",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20.5h4",
  queue: "M4 5h16v4H4zM4 11h16v4H4zM7 18.5h10",
  doc: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  cloud: "M7 18.5a4 4 0 0 1-.500-8 6 6 0 0 1 11.5 1 3.5 3.5 0 0 1-.500 7z",
  block: "M5 5h14v14H5z",
  undo: "M9 7L4.5 11.5 9 16M5 11.5h9a5 5 0 0 1 0 10h-2",
  redo: "M15 7l4.5 4.5L15 16M19 11.5h-9a5 5 0 0 0 0 10h2",
  dots: "M6 12h.01M12 12h.01M18 12h.01",
  repeat: "M4 11a8 8 0 0 1 14-4l2 2M20 4v5h-5M20 13a8 8 0 0 1-14 4l-2-2M4 20v-5h5",
  check: "M5 12.5l4.5 4.5L19 7.5",
  cross: "M6.5 6.5l11 11M17.5 6.5l-11 11",
  stop: "M7 7h10v10H7z",
};

const BY_CATEGORY: Record<string, string> = {
  Логика: "logic", Web: "web", Excel: "table", Файлы: "folder", Desktop: "window", "Vision · Citrix": "eye",
  "OCR · Документы": "scan", ИИ: "spark", Банк: "bank", Данные: "data", "Списки и словари": "list", "Дата и время": "clock",
  Интеграции: "plug", Почта: "mail", Уведомления: "bell", Очереди: "queue", Документы: "doc", ЭДО: "doc",
  Яндекс: "cloud", "Яндекс · Хранилища": "cloud",
};
export const categoryIcon = (category?: string) => BY_CATEGORY[category || ""] || "block";

export function Icon({ name, size = 16 }: { name: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={name === "dots" ? 3 : 1.8}
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className="icon">
      <path d={PATHS[name] || PATHS.block} />
    </svg>
  );
}
