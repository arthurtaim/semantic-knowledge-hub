import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { SessionResponse } from "../api/types";
import { GraphViewsNav } from "../components/GraphViewsNav";
import { SessionContext } from "../lib/session";
import { session } from "./fixtures";

function nav(features: Partial<SessionResponse["features"]>) {
  const value: SessionResponse = { ...session, features: { ...session.features, ...features } };
  return render(
    <SessionContext.Provider value={value}>
      <MemoryRouter>
        <GraphViewsNav current="/graph" />
      </MemoryRouter>
    </SessionContext.Provider>,
  );
}

describe("DEF-53 feature gates in the knowledge-map navigation", () => {
  it("shows all three views when the features are on (the default)", () => {
    nav({});
    expect(screen.getByRole("link", { name: "Предметные сущности" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Связи на проверке" })).toBeInTheDocument();
  });

  it("hides a view whose feature is switched off on the stand", () => {
    nav({ relationship_discovery: false });
    expect(screen.getByRole("link", { name: "Предметные сущности" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Связи на проверке" })).not.toBeInTheDocument();
  });

  it("keeps the document graph when both M9 and M10 are off", () => {
    nav({ entity_graph: false, relationship_discovery: false });
    expect(screen.getByRole("link", { name: "Документы" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Предметные сущности" })).not.toBeInTheDocument();
  });
});
