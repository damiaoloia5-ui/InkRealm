/** Decode the saved envelope before replacing a tool's renderable form. */
export function worksheetSnapshot<T extends object>(
  result: unknown,
  defaults: T,
): { revision: number; content: T } {
  const fail = () => {
    throw new Error(
      "已保存的工具资料不完整或无法识别。原资料未改动，请保留备份并联系支持；仍可使用其他创作工具。",
    );
  };
  if (!result || typeof result !== "object" || Array.isArray(result))
    return fail();
  const { revision, content } = result as Record<string, unknown>;
  if (
    typeof revision !== "number" ||
    !Number.isSafeInteger(revision) ||
    revision < 0
  )
    return fail();
  if (!content || typeof content !== "object" || Array.isArray(content))
    return fail();
  if (revision === 0) {
    if (Object.keys(content).length) return fail();
    return { revision, content: defaults };
  }
  const fields = content as Record<string, unknown>;
  for (const [key, initial] of Object.entries(defaults)) {
    if (!Object.hasOwn(fields, key)) return fail();
    const value = fields[key];
    if (Array.isArray(initial)) {
      if (!Array.isArray(value)) return fail();
    } else if (initial === null) {
      if (value !== null) return fail();
    } else if (
      value === null ||
      Array.isArray(value) ||
      typeof value !== typeof initial
    ) {
      return fail();
    }
  }
  return { revision, content: content as T };
}
