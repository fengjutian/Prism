import {renderToStaticMarkup} from "react-dom/server";
import {expect, it} from "vitest";
import {Checkbox} from "./checkbox";

it("forwards form and accessibility attributes to the checkbox", () => {
  const html = renderToStaticMarkup(
    <Checkbox id="agree" name="agree" aria-label="Agree" data-testid="agree-checkbox" />,
  );
  expect(html).toContain('id="agree"');
  expect(html).toContain('name="agree"');
  expect(html).toContain('aria-label="Agree"');
  expect(html).toContain('data-testid="agree-checkbox"');
});
