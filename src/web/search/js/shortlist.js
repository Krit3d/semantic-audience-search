export function getAuthorSearchQuery(store) {
  if (store.searchMode === "similar") {
    return store.searchQuery || store.queryMetadata?.original_query || store.brandDescription || "";
  }
  return store.brandDescription || "";
}

export async function addAuthorToCrmShortlist(api, author, userEmail, searchQuery) {
  const accountId = author.account_id ?? author.id ?? author.username ?? author.handle ?? author.platform_id;
  if (!accountId) throw new Error("Не удалось определить автора");
  const platform = author.platform || author.Platform;
  try {
    await api.exportToCrmShortlist([String(accountId)], userEmail, searchQuery);
  } catch (err) {
    if (err?.status !== 404 || !(author.username || author.handle) || !platform) throw err;
    await api.addCreatorManual({ ...author, platform }, searchQuery);
  }
}
