import type {ExplorerDetails} from "./explorer";

type Metadata = Record<string, unknown>;
export type EntityTypeFamily = "text" | "number" | "date" | "boolean" | "binary" | "other";
export interface EntityColumn {
  name: string; position: number; type: string; family: EntityTypeFamily;
  nullable: boolean | null; length: number | null; lengthUnit: "characters" | "bytes" | null;
  precision: number | null; precisionRadix: number | null; scale: number | null; datetimePrecision: number | null; defaultValue: string | null;
  identity: boolean; computed: boolean; comment: string | null; primary: boolean; foreign: boolean; inferred: boolean;
}
export interface EntityIndex {
  name: string; type: string; columns: string[]; included: string[];
  unique: boolean | null; primary: boolean; predicate: string | null;
}
export interface EntityKey {
  name: string; kind: "primary" | "foreign" | "unique" | "check"; columns: string[];
  target: string; targetColumns: string[]; onDelete: string | null; onUpdate: string | null; expression: string | null;
}
export interface EntityMetadata {
  name: string; qualifiedName: string; database: string; catalog: string; schema: string; dbType: string;
  kind: string; columns: EntityColumn[]; columnsKnown: boolean; indexes: EntityIndex[]; keys: EntityKey[];
  indexesKnown: boolean; primaryKnown: boolean; foreignKnown: boolean; uniqueKnown: boolean; checksKnown: boolean;
  rowCount: string | null; estimated: boolean | null; rowSource: string | null; sizeBytes: number | null; sizePretty: string | null;
  sizeSource: string | null; sizeScope: string | null; partial: boolean; comment: string | null; definition: string; generatedDefinition: boolean;
  parameters: EntityColumn[]; rawParameters: Metadata[];
}

const record = (value: unknown): Metadata => value && typeof value === "object" && !Array.isArray(value) ? value as Metadata : {};
const rows = (value: unknown): Metadata[] => Array.isArray(value) ? value.map(record) : [];
const text = (value: unknown): string => typeof value === "string" ? value : typeof value === "number" || typeof value === "boolean" ? String(value) : "";
const first = (...values: unknown[]): unknown => values.find(value => value !== undefined && value !== null && value !== "");
const number = (value: unknown): number | null => {
  if ((typeof value !== "number" && typeof value !== "string") || value === "") return null;
  const parsed = Number(value); return Number.isFinite(parsed) ? parsed : null;
};
export function metadataBoolean(value: unknown): boolean | null {
  if (value === true || value === 1) return true;
  if (value === false || value === 0) return false;
  if (typeof value !== "string") return null;
  if (["yes", "true", "1", "y", "t"].includes(value.trim().toLowerCase())) return true;
  if (["no", "false", "0", "n", "f"].includes(value.trim().toLowerCase())) return false;
  return null;
}
function names(value: unknown): string[] {
  if (typeof value === "string") return value.split(",").map(item => item.trim()).filter(Boolean);
  return Array.isArray(value) ? value.map(item => typeof item === "object" ? text(first(record(item).name, record(item).column_name)) : text(item)).filter(Boolean) : [];
}
function constraintKnown(details: ExplorerDetails, field: string, flag: string): boolean {
  return details[flag] === true || details[flag] !== false && !details.metadata_partial && Object.hasOwn(details, field);
}
export function entityTypeFamily(type: string): EntityTypeFamily {
  const base = type.toLowerCase().trim();
  if (/^(?:varbinary|binary|bytea|blob|image)/.test(base)) return "binary";
  if (/^(?:bool|bit\b)/.test(base)) return "boolean";
  if (/^(?:smallint|tinyint|bigint|int|integer|decimal|numeric|number|float|double|real|money|smallmoney)/.test(base)) return "number";
  if (/^(?:date|time|timestamp|interval)/.test(base)) return "date";
  if (/^(?:n?varchar|n?char|character|text|ntext|string|clob|citext|uuid|uniqueidentifier)/.test(base)) return "text";
  return "other";
}
function column(value: Metadata, index: number): EntityColumn {
  let type = text(first(value.display_type, value.data_type, value.type, value.dtype));
  const family = entityTypeFamily(type);
  let length = number(first(value.character_maximum_length, value.max_length, value.character_length));
  let precision = number(first(value.numeric_precision, value.precision));
  let scale = number(first(value.numeric_scale, value.scale));
  const dimensions = /\(\s*(max|\d+)(?:\s*,\s*(\d+))?\s*\)/i.exec(type);
  if (dimensions && (family === "text" || family === "binary")) length ??= dimensions[1].toLowerCase() === "max" ? -1 : Number(dimensions[1]);
  if (dimensions && /^(?:decimal|numeric|number)\b/i.test(type)) {
    precision ??= Number(dimensions[1]); scale ??= dimensions[2] === undefined ? null : Number(dimensions[2]);
  }
  if (!/[<(\[]/.test(type)) {
    if ((family === "text" || family === "binary") && length !== null) type += `(${length < 0 ? "max" : length})`;
    else if (/^(?:decimal|numeric|number)$/i.test(type) && precision !== null) type += `(${precision}${scale !== null ? `,${scale}` : ""})`;
  }
  const defaultValue = first(value.default, value.column_default, value.default_value);
  return {
    name: text(first(value.name, value.column_name)), position: number(value.ordinal_position) ?? index + 1, type, family,
    nullable: metadataBoolean(first(value.nullable, value.is_nullable)), length,
    lengthUnit: value.max_length_unit === "bytes" || family === "binary" ? "bytes" : value.max_length_unit === "characters" || family === "text" ? "characters" : null,
    precision, precisionRadix:number(value.numeric_precision_radix),scale,datetimePrecision:number(value.datetime_precision),defaultValue: defaultValue === undefined ? null : typeof defaultValue === "object" ? text(first(record(defaultValue).sqltext, record(defaultValue).expression)) || null : text(defaultValue),
    identity: metadataBoolean(value.is_identity) === true || metadataBoolean(value.identity) === true || Object.keys(record(value.identity)).length > 0,
    computed: metadataBoolean(value.computed) === true || Object.keys(record(value.computed)).length > 0,
    comment: text(first(value.comment, value.description)) || null, primary: false, foreign: false,
    inferred: value.inferred === true || value.partial === true,
  };
}
function indexes(details: ExplorerDetails): EntityIndex[] {
  return rows(details.indexes).map(value => ({
    name: text(first(value.name, value.index_name)), type: text(first(value.type, value.type_desc, value.index_type)),
    columns: names(first(value.column_names, value.columns, value.constrained_columns)),
    included: names(first(value.include_columns, value.included_columns)),
    unique: metadataBoolean(first(value.unique, value.is_unique)), primary: metadataBoolean(first(value.primary, value.is_primary_key)) === true,
    predicate: text(first(value.filter_definition, value.filter, record(value.dialect_options).postgresql_where, record(value.dialect_options).mssql_where)) || null,
  }));
}
function keys(details: ExplorerDetails, indexes: EntityIndex[]): EntityKey[] {
  const result: EntityKey[] = [];
  const append = (value: Metadata, kind: EntityKey["kind"]) => {
    const columns = names(first(value.constrained_columns, value.column_names, value.columns));
    if (kind === "primary" && !columns.length) return;
    const options = record(value.options);
    result.push({name: text(first(value.name, value.constraint_name)), kind, columns,
      target: [text(first(value.referred_catalog, value.referred_database)), text(value.referred_schema), text(first(value.referred_table, value.referenced_table))].filter(Boolean).join("."),
      targetColumns: names(first(value.referred_columns, value.referenced_columns)),
      onDelete: text(first(options.ondelete, value.ondelete, value.delete_rule)) || null,
      onUpdate: text(first(options.onupdate, value.onupdate, value.update_rule)) || null,
      expression: text(first(value.sqltext, value.expression, value.definition)) || null});
  };
  const primary = record(details.primary_key);
  if (Object.keys(primary).length) append(primary, "primary");
  if (!result.some(key => key.kind === "primary")) for (const index of indexes.filter(index => index.primary)) append({name:index.name,columns:index.columns}, "primary");
  for (const value of rows(details.foreign_keys)) append(value, "foreign");
  for (const value of rows(details.unique_constraints)) append(value, "unique");
  for (const value of rows(details.check_constraints)) append(value, "check");
  return result;
}
function rowCount(value: unknown): string | null {
  if (typeof value === "number") return Number.isFinite(value) && value >= 0 ? String(Math.trunc(value)) : null;
  return typeof value === "string" && /^\d+$/.test(value.trim()) ? value.trim() : null;
}
export function entityMetadata(details: ExplorerDetails, identifier: string): EntityMetadata {
  const normalizedIndexes = indexes(details), normalizedKeys = keys(details, normalizedIndexes);
  const primary = new Set(normalizedKeys.filter(key => key.kind === "primary").flatMap(key => key.columns));
  const foreign = new Set(normalizedKeys.filter(key => key.kind === "foreign").flatMap(key => key.columns));
  const columns = rows(details.columns).map(column).map(value => ({...value, primary:primary.has(value.name),foreign:foreign.has(value.name)}));
  const size = number(details.size_bytes);
  return {
    name: text(first(details.entity_name, details.name)) || identifier, qualifiedName:text(details.qualified_name) || identifier,
    database:text(details.database),catalog:text(details.catalog),schema:text(details.schema),dbType:text(details.db_type),
    kind:text(first(details.entity_type, details.kind)) || "table", columns, columnsKnown:Array.isArray(details.columns),indexes:normalizedIndexes,keys:normalizedKeys,
    indexesKnown:constraintKnown(details,"indexes","indexes_supported"),primaryKnown:constraintKnown(details,"primary_key","primary_key_supported") || normalizedKeys.some(key => key.kind === "primary"),
    foreignKnown:constraintKnown(details,"foreign_keys","foreign_keys_supported"),uniqueKnown:constraintKnown(details,"unique_constraints","unique_constraints_supported"),checksKnown:constraintKnown(details,"check_constraints","check_constraints_supported"),
    rowCount:rowCount(details.row_count),estimated:metadataBoolean(details.row_count_estimated),rowSource:text(details.row_count_source) || null,
    sizeBytes:size !== null && size >= 0 ? size : null,sizePretty:text(details.size_pretty) || null,sizeSource:text(details.size_source) || null,
    sizeScope:text(details.size_scope)||null,partial:details.metadata_partial === true || columns.some(value => value.inferred),comment:text(first(details.comment,details.description)) || null,
    definition:text(details.definition),generatedDefinition:details.definition_is_generated === true,
    parameters:rows(details.parameters).map(column),rawParameters:rows(details.parameters),
  };
}
export function formatEntityCount(value: string | number | null, locale: string): string {
  if (value === null) return "—";
  try { return BigInt(value).toLocaleString(locale); } catch { return String(value); }
}
export function formatEntitySize(value: number | null, locale: string): string {
  if (value === null) return "—";
  const units = ["B","KB","MB","GB","TB","PB","EB","ZB"],power=Math.min(Math.floor(Math.log(Math.max(1,value))/Math.log(1024)),units.length-1);
  return `${(value / 1024 ** power).toLocaleString(locale,{maximumFractionDigits:power ? 2 : 0})} ${units[power]}`;
}
