import {expect, it} from "vitest";
import {loadAll} from "./loadAll";

it("includes skills beyond 200 even when the server returns smaller pages", async () => {
  const skills = Array.from({length: 235}, (_, id) => ({id, enabled: id % 2 === 0}));
  const loaded = await loadAll(async (offset, limit) => ({
    items: skills.slice(offset, offset + Math.min(60, limit)),
    offset,
    limit,
    total: skills.length,
  }));
  expect(loaded).toEqual(skills);
});
