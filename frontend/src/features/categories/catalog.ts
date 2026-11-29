import type { Catalog, Category, ReviewBox } from "./types";

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("JSONの形式が正しくありません。");
  return value as Record<string, unknown>;
}
function positiveId(value: unknown): number {
  if (!Number.isSafeInteger(value) || (value as number) <= 0) throw new Error("IDは正の整数で指定してください。");
  return value as number;
}
function categories(value: unknown): Category[] {
  if (!Array.isArray(value) || !value.length) throw new Error("カテゴリ一覧が空です。");
  const ids = new Set<number>();
  return value.map((item) => {
    const data = record(item);
    const id = positiveId(data.id);
    if (ids.has(id)) throw new Error(`カテゴリID ${id} が重複しています。`);
    ids.add(id);
    if (typeof data.name !== "string" || !data.name.trim()) throw new Error("カテゴリ名が空です。");
    const aliases = data.aliases ?? [];
    if (!Array.isArray(aliases) || aliases.some((alias) => typeof alias !== "string")) throw new Error("別名は文字列の配列で指定してください。");
    for (const key of ["parentName", "description"] as const) {
      if (data[key] !== undefined && typeof data[key] !== "string") throw new Error("カテゴリの親名称・説明は文字列で指定してください。");
    }
    return { id, name: data.name.trim(), aliases: aliases as string[],
      ...(typeof data.parentName === "string" ? { parentName: data.parentName.trim() } : {}),
      ...(typeof data.description === "string" ? { description: data.description } : {}) };
  });
}
export function parseCatalog(value: unknown): Catalog {
  const data = record(value);
  if (typeof data.version !== "string" || !data.version.trim()) throw new Error("対応表のversionが必要です。");
  const sourceCategories = categories(data.sourceCategories);
  const targetCategories = categories(data.targetCategories);
  if (!Array.isArray(data.mappings)) throw new Error("対応表mappingsが必要です。");
  const mapped = new Set<number>();
  const mappings = data.mappings.map((item) => {
    const mapping = record(item);
    const sourceCategoryId = positiveId(mapping.sourceCategoryId);
    const targetCategoryId = positiveId(mapping.targetCategoryId);
    const rawCandidates = mapping.candidateTargetCategoryIds ?? [targetCategoryId];
    if (!Array.isArray(rawCandidates) || !rawCandidates.length) throw new Error("置換候補が空です。");
    const candidateTargetCategoryIds = rawCandidates.map(positiveId);
    if (new Set(candidateTargetCategoryIds).size !== candidateTargetCategoryIds.length || !candidateTargetCategoryIds.includes(targetCategoryId)
      || candidateTargetCategoryIds.some((id) => !targetCategories.some((c) => c.id === id))) throw new Error("置換候補のIDが不正です。");
    if (mapping.requiresChoice !== undefined && typeof mapping.requiresChoice !== "boolean") throw new Error("候補選択フラグが不正です。");
    if (candidateTargetCategoryIds.length > 1 && mapping.requiresChoice !== true) throw new Error("複数の置換候補は選択が必要です。");
    if (!sourceCategories.some((c) => c.id === sourceCategoryId) || !targetCategories.some((c) => c.id === targetCategoryId)) throw new Error("対応表に存在しないカテゴリIDがあります。");
    if (mapped.has(sourceCategoryId)) throw new Error("一つの元カテゴリに複数の置換先は指定できません。");
    mapped.add(sourceCategoryId);
    return mapping.candidateTargetCategoryIds !== undefined || mapping.requiresChoice !== undefined
      ? { sourceCategoryId, targetCategoryId, candidateTargetCategoryIds, requiresChoice: mapping.requiresChoice === true }
      : { sourceCategoryId, targetCategoryId };
  });
  return { version: data.version.trim(), datasetId: positiveId(data.datasetId), sourceCategories, targetCategories, mappings };
}
export function suggestedCategory(catalog: Catalog, box: ReviewBox): Category | undefined {
  const mapping = catalog.mappings.find((m) => m.sourceCategoryId === box.originalCategoryId);
  if (mapping?.requiresChoice) return undefined;
  return catalog.targetCategories.find((c) => c.id === mapping?.targetCategoryId);
}
export function candidateCategories(catalog: Catalog, box: ReviewBox): Category[] {
  const mapping = catalog.mappings.find((m) => m.sourceCategoryId === box.originalCategoryId);
  const ids = mapping ? mapping.candidateTargetCategoryIds ?? [mapping.targetCategoryId] : [];
  return ids.map((id) => catalog.targetCategories.find((category) => category.id === id)).filter((category): category is Category => category !== undefined);
}
export function searchCategories(categories: Category[], query: string): Category[] {
  const terms = query.normalize("NFKC").toLocaleLowerCase().trim().split(/\s+/).filter(Boolean);
  return categories.filter((c) => {
    const haystack = [c.name, ...c.aliases].join(" ").normalize("NFKC").toLocaleLowerCase();
    return terms.every((term) => haystack.includes(term) || String(c.id) === term);
  });
}
