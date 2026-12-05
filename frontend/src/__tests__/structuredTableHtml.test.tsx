import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { SafeHtml } from "../components/SafeHtml";

/*
 * M12-G4-09 (defence in depth): the server renders a ```skh-table block with `rowspan` / `colspan` and sanitizes it
 * (nh3, integers 2…20 only); the browser sanitizes the HTML a second time with DOMPurify. The spans must survive that
 * second pass, and nothing executable may — even if a server bug ever let it through.
 */
function shown(html: string): HTMLElement {
  const { container } = render(
    <MemoryRouter>
      <SafeHtml html={html} className="prose" />
    </MemoryRouter>,
  );
  return container.querySelector(".prose") as HTMLElement;
}

describe("SafeHtml keeps merged cells and drops anything executable", () => {
  it("rowspan / colspan of th and td reach the page", () => {
    const root = shown(
      '<table>\n<tbody>\n<tr>\n<th colspan="2">Сводка выгрузки</th>\n</tr>\n<tr>\n<td rowspan="2">Синтетический модуль</td>\n' +
        '<td class="md-align-right">Частота: ежедневно</td>\n</tr>\n<tr>\n<td>Ключ: <code>demo_key</code></td>\n</tr>\n</tbody>\n</table>\n',
    );
    expect(root.querySelector("th")?.getAttribute("colspan")).toBe("2");
    expect(root.querySelector("td")?.getAttribute("rowspan")).toBe("2");
    expect(root.querySelector("td.md-align-right")).not.toBeNull();
    expect(root.querySelectorAll("td code")).toHaveLength(1);
  });

  it("event handlers, scripts, styles and javascript: links in a cell are removed", () => {
    const root = shown(
      '<table><tbody><tr><td rowspan="2" onmouseover="alert(1)" style="color:red">A<script>alert(2)</script>' +
        '<img src="x" onerror="alert(3)"><a href="javascript:alert(4)">ссылка</a></td></tr></tbody></table>',
    );
    const cell = root.querySelector("td") as HTMLElement;
    expect(cell.getAttribute("rowspan")).toBe("2");
    expect(cell.hasAttribute("onmouseover")).toBe(false);
    expect(cell.hasAttribute("style")).toBe(false);
    expect(root.querySelector("script, img")).toBeNull();
    expect(root.querySelector("a")?.hasAttribute("href") ?? false).toBe(false);
    expect(root.innerHTML).not.toMatch(/onerror|onmouseover|javascript:/i);
  });
});
