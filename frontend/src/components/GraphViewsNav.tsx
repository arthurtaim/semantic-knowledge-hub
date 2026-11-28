import { Link } from "react-router-dom";

/** The views of the knowledge map: documents (WikiLinks and declared relations), domain entities (M9) and the review
 * queue of relationship candidates (M10). The current view is marked for assistive technology. */
const VIEWS = [
  { to: "/graph", label: "Документы" },
  { to: "/graph/entities", label: "Предметные сущности" },
  { to: "/graph/discovery", label: "Связи на проверке" },
] as const;

export function GraphViewsNav({ current }: { current: (typeof VIEWS)[number]["to"] }) {
  return (
    <nav className="graph-views" aria-label="Виды карты знаний">
      {VIEWS.map((view) => (
        <Link
          key={view.to}
          to={view.to}
          className={view.to === current ? "graph-views__link graph-views__link--current" : "graph-views__link"}
          aria-current={view.to === current ? "page" : undefined}
        >
          {view.label}
        </Link>
      ))}
    </nav>
  );
}
