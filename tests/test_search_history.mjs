import test, { beforeEach } from "node:test";
import assert from "node:assert/strict";

import { AppStore } from "../src/web/search/js/store.js";
import { renderSearchHistory } from "../src/web/search/js/render.js";

function createStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.has(key) ? values.get(key) : null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
    clear: () => values.clear(),
    key: (index) => Array.from(values.keys())[index] || null,
    get length() { return values.size; },
  };
}

globalThis.window = { addEventListener() {} };
globalThis.localStorage = createStorage();
globalThis.sessionStorage = createStorage();

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

test("каждый поиск создаёт вкладку, а переключение восстанавливает запрос и результаты", () => {
  const store = new AppStore();
  store.rememberSearch({ query: "Авто и мотоциклы", results: [{ id: 1 }], searchMode: "direct" });
  const firstId = store.activeSearchId;
  store.rememberSearch({ query: "Натуральная косметика", results: [{ id: 2 }, { id: 3 }], searchMode: "direct" });

  assert.equal(store.searchHistory.length, 2);
  assert.equal(store.searchHistory[0].results.length, 2);
  assert.equal(store.selectSearch(firstId), true);
  assert.equal(store.targetAudienceDescription, "Авто и мотоциклы");
  assert.deepEqual(store.searchResults, [{ id: 1 }]);
  assert.equal(store.activeSearchId, firstId);
});

test("история сохраняется в сессии и переживает создание нового store", () => {
  const store = new AppStore();
  store.rememberSearch({ query: "Детские товары", results: [{ id: 1 }], searchMode: "direct" });
  store.persistSession();

  const restored = new AppStore();
  assert.equal(restored.searchHistory.length, 1);
  assert.equal(restored.activeSearchId, store.activeSearchId);
  assert.equal(restored.searchHistory[0].query, "Детские товары");
});

test("панель содержит только количество авторов и цветные вкладки без аналитики", () => {
  const container = { innerHTML: "" };
  renderSearchHistory([
    { id: "one", query: "Первый запрос", results: [{ id: 1 }], colorIndex: 0 },
    { id: "two", query: "Второй запрос", results: [{ id: 2 }, { id: 3 }], colorIndex: 1 },
  ], "two", 2, container);

  assert.match(container.innerHTML, />2<\//);
  assert.match(container.innerHTML, /автора найдено/);
  assert.match(container.innerHTML, /Первый запрос/);
  assert.match(container.innerHTML, /Второй запрос/);
  assert.match(container.innerHTML, /aria-selected="true"/);
  assert.doesNotMatch(container.innerHTML, /Аналитика пайплайна|мс|Qdrant|Graph/);
});


test("показываются пять запросов, остальные в «Ещё», а активный старый запрос остаётся видимым", () => {
  const history = Array.from({ length: 12 }, (_, index) => ({
    id: `search-${index}`,
    query: `Запрос ${index}`,
    results: [{ id: index }],
    colorIndex: index,
  }));
  const container = { innerHTML: "" };
  renderSearchHistory(history, "search-10", 1, container);

  const visibleMarkup = container.innerHTML.split('aria-label="Предыдущие запросы">')[1].split("</div>")[0];
  const visibleTabs = visibleMarkup.match(/role="tab"/g) || [];
  assert.equal(visibleTabs.length, 5);
  assert.match(visibleMarkup, /data-search-id="search-10"/);
  assert.match(visibleMarkup, /aria-selected="true"/);
  assert.match(container.innerHTML, /Ещё 7/);
});
