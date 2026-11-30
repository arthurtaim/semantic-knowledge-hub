import { Link } from "react-router-dom";
import { useSession } from "../lib/session";

/** The views of the knowledge map: documents (WikiLinks and declared relations), domain entities (M9) and the review
 * queue of relationship candidates (M10). The current view is marked for assistive technology. */
const VIEWS = [
  { to: "/graph", label: "Документы", feature: null },
  { to: "/graph/entities", label: "Предметные сущности", feature: "entity_graph" },
  { to: "/graph/discovery", label: "Связи на проверке", feature: "relationship_discovery" },
] as const;

export function GraphViewsNav({ current }: { current: (typeof VIEWS)[number]["to"] }) {
  const features = useSession()?.features;
  // DEF-53: a section switched off on the stand is not offered (absent flag = on, for older backends).
  const views = VIEWS.filter((view) => view.feature === null || features?.[view.feature] !== false);
  return (
    <nav className="graph-views" aria-label="Виды карты знаний">
      {views.map((view) => (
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
