import test from "node:test";
import assert from "node:assert/strict";

import { addAuthorToCrmShortlist } from "../src/web/search/js/shortlist.js";

function apiDouble(exportError = null) {
  const calls = { exported: [], manual: [] };
  return {
    calls,
    async exportToCrmShortlist(...args) {
      calls.exported.push(args);
      if (exportError) throw exportError;
    },
    async addCreatorManual(...args) {
      calls.manual.push(args);
    },
  };
}

test("существующий автор добавляется в шорт-лист без ручного создания", async () => {
  const api = apiDouble();
  await addAuthorToCrmShortlist(api, { account_id: 42, platform: "INSTAGRAM", username: "creator" }, "owner@example.com", "Финансы");

  assert.deepEqual(api.calls.exported, [[["42"], "owner@example.com", "Финансы"]]);
  assert.equal(api.calls.manual.length, 0);
});

test("отсутствующий в базе автор создаётся и добавляется в шорт-лист", async () => {
  const error = new Error("Указанные авторы не найдены в базе");
  error.status = 404;
  const api = apiDouble(error);
  await addAuthorToCrmShortlist(api, { id: "external-1", Platform: "INSTAGRAM", username: "new_creator" }, "", "Личные финансы");

  assert.equal(api.calls.manual.length, 1);
  assert.deepEqual(api.calls.manual[0], [
    { id: "external-1", Platform: "INSTAGRAM", platform: "INSTAGRAM", username: "new_creator" },
    "Личные финансы",
  ]);
});

test("другие ошибки API не скрываются ручным созданием автора", async () => {
  const error = new Error("Ошибка сервера");
  error.status = 500;
  const api = apiDouble(error);

  await assert.rejects(
    addAuthorToCrmShortlist(api, { id: 42, platform: "INSTAGRAM", username: "creator" }, "", ""),
    (received) => received === error,
  );
  assert.equal(api.calls.manual.length, 0);
});
