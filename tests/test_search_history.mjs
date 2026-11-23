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
  assert.equal(store.searchQuery, "Авто и мотоциклы");
  assert.equal(store.brandDescription, "Авто и мотоциклы");
  assert.equal(store.targetAudienceDescription, "");
  assert.deepEqual(store.searchResults, [{ id: 1 }]);
  assert.equal(store.activeSearchId, firstId);
});

test("портрет ЦА не заменяет исходный запрос после анализа бренда", () => {
  const store = new AppStore();
  const brand = "Натуральная косметика для чувствительной кожи";
  const audience = "Женщины 25–45 лет, интересуются уходом за кожей";
  store.brandDescription = brand;
  store.searchQuery = brand;

  store.applyBrandAnalysis({
    target_audience_description: audience,
    direct_cluster: { name: "Уходовая косметика", dense_query: "косметика уход за кожей", semantic_topics: [] },
    audience_clusters: [],
    inferred_filters: null,
  });
  const request = store.buildSearchRequest(store.searchQuery);

  assert.equal(store.searchQuery, brand);
  assert.equal(store.targetAudienceDescription, audience);
  assert.equal(request.query, audience);
  assert.deepEqual(request.direct_cluster, { name: "Уходовая косметика", dense_query: "косметика уход за кожей", semantic_topics: [] });
});

test("история сохраняет исходный запрос и портрет ЦА раздельно", () => {
  const store = new AppStore();
  store.rememberSearch({
    query: "Детские товары",
    targetAudienceDescription: "Родители детей дошкольного возраста",
    results: [{ id: 1 }],
    searchMode: "direct",
  });
  store.selectSearch(store.activeSearchId);

  assert.equal(store.searchQuery, "Детские товары");
  assert.equal(store.brandDescription, "Детские товары");
  assert.equal(store.targetAudienceDescription, "Родители детей дошкольного возраста");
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


test("каждый запрос восстанавливает свои фильтры, включая последние изменения перед переключением", () => {
  const store = new AppStore();
  const firstFilters = {
    selectedCountries: ["RU", "DE"],
    selectedGender: "female",
    isGenderManuallySet: true,
    isCountryManuallySet: true,
    selectedLanguages: ["ru"],
    minFollowers: 1000,
    maxFollowers: 50000,
    minErr: 2.5,
    platformFilter: "telegram",
    sortFilter: "followers",
    reachFilter: "micro",
    authorType: "blogger",
    matchTypeFilter: "exact",
    selectedTone: "expert",
    selectedHormones: ["adrenaline"],
    stopTopicsInput: "политика, новости",
  };
  Object.assign(store, firstFilters);
  store.rememberSearch({ query: "Первый запрос", results: [{ id: 1 }], searchMode: "direct" });
  const firstId = store.activeSearchId;

  Object.assign(store, {
    selectedCountries: ["US"],
    selectedGender: "male",
    selectedLanguages: ["en"],
    minFollowers: 2000,
    maxFollowers: 60000,
    minErr: 4,
    platformFilter: "instagram",
    sortFilter: "err",
    reachFilter: "macro",
    authorType: "brand",
    matchTypeFilter: "semantic",
    selectedTone: "friendly",
    selectedHormones: ["oxytocin", "serotonin"],
    stopTopicsInput: "реклама",
  });
  store.rememberSearch({ query: "Второй запрос", results: [{ id: 2 }], searchMode: "direct" });
  const secondId = store.activeSearchId;

  store.maxFollowers = 90000;
  store.toggleLanguage("de");
  store.selectSearch(firstId);

  assert.deepEqual(store.captureSearchFilters(), firstFilters);

  store.selectSearch(secondId);
  assert.equal(store.maxFollowers, 90000);
  assert.deepEqual(store.selectedLanguages, ["en", "de"]);
  assert.equal(store.platformFilter, "instagram");
  assert.equal(store.sortFilter, "err");
  assert.equal(store.reachFilter, "macro");
  assert.equal(store.matchTypeFilter, "semantic");
  assert.equal(store.selectedTone, "friendly");
  assert.deepEqual(store.selectedHormones, ["oxytocin", "serotonin"]);
  assert.equal(store.stopTopicsInput, "реклама");

  store.persistSession();
  const restored = new AppStore();
  assert.equal(restored.activeSearchId, secondId);
  assert.equal(restored.maxFollowers, 90000);
  assert.deepEqual(restored.selectedLanguages, ["en", "de"]);
  restored.selectSearch(firstId);
  assert.deepEqual(restored.captureSearchFilters(), firstFilters);
});

test("сброс к бренду сохраняет прежние запросы для показа на первом шаге", () => {
  const store = new AppStore();
  store.brandDescription = "Натуральная косметика";
  store.targetAudienceDescription = "Женщины 25–45 лет";
  store.currentStep = 3;
  store.rememberSearch({
    query: "Натуральная косметика",
    targetAudienceDescription: "Женщины 25–45 лет",
    results: [{ id: 1 }],
    searchMode: "direct",
  });

  store.resetAudienceState();

  assert.equal(store.currentStep, 1);
  assert.equal(store.activeSearchId, null);
  assert.equal(store.searchResults.length, 0);
  assert.equal(store.searchHistory.length, 1);
  assert.equal(store.searchHistory[0].query, "Натуральная косметика");
  assert.equal(store.brandDescription, "Натуральная косметика");
});
