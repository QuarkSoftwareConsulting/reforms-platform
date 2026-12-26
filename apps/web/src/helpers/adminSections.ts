/**
 * Secciones del backoffice. Cada una es una subruta (`/admin/solicitudes`...): se puede
 * enlazar, el boton "atras" funciona y solo se cargan los datos de la que se abre.
 *
 * Fuera del componente de navegacion porque las paginas (Server Components) lo leen
 * para su titulo, y de un modulo "use client" solo recibirian una referencia.
 */
/** Flag que enciende la conexion con asistentes IA (MCP); el backend tambien la comprueba. */
export const AI_ASSISTANTS_FLAG = "admin.ai-assistants";

export const ADMIN_SECTIONS = [
  { key: "overview", suffix: "" },
  { key: "professionals", suffix: "/profesionales" },
  { key: "leads", suffix: "/solicitudes" },
  { key: "purchases", suffix: "/compras" },
  { key: "pricing", suffix: "/precios" },
  { key: "catalog", suffix: "/catalogo" },
  { key: "assistants", suffix: "/asistentes-ia", flag: AI_ASSISTANTS_FLAG },
] as const;

export type AdminSection = (typeof ADMIN_SECTIONS)[number]["key"];
