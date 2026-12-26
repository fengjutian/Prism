import {renderToStaticMarkup} from "react-dom/server";
import {expect, it} from "vitest";
import {Switch} from "./switch";

it("forwards form and accessibility attributes to the switch", () => {
  const html = renderToStaticMarkup(
    <Switch id="notify" name="notify" aria-label="Enable notifications" data-testid="notify-switch" />,
  );
  expect(html).toContain('id="notify"');
  expect(html).toContain('name="notify"');
  expect(html).toContain('aria-label="Enable notifications"');
  expect(html).toContain('data-testid="notify-switch"');
});
