import {
  pgTable,
  uuid,
  text,
  integer,
  doublePrecision,
  boolean,
  timestamp,
  jsonb,
  bigint,
  bigserial,
  index,
  uniqueIndex,
} from "drizzle-orm/pg-core";
import { relations, sql } from "drizzle-orm";

// 1. assemblies
export const assemblies = pgTable(
  "assemblies",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    slug: text("slug").notNull().unique(),
    name: text("name").notNull(),
    family: text("family").notNull(),
    backend: text("backend").notNull().default("opencascade"),
    sourcePath: text("source_path"),
    currentRevisionId: uuid("current_revision_id"),
    currentVersion: integer("current_version").notNull().default(1),
    status: text("status").notNull().default("active"),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [
    index("idx_assemblies_family").on(table.family),
    index("idx_assemblies_status").on(table.status),
  ]
);

// 2. components
export const components = pgTable(
  "components",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    assemblyId: uuid("assembly_id")
      .notNull()
      .references(() => assemblies.id, { onDelete: "cascade" }),
    componentKey: text("component_key").notNull(),
    name: text("name").notNull(),
    ownerGroup: text("owner_group").notNull().default("mechanical"),
    material: text("material").notNull().default("6061-T6 Aluminum"),
    metadataJson: jsonb("metadata_json").$type<Record<string, unknown>>().notNull().default({}),
  },
  (table) => [
    uniqueIndex("uq_components_assembly_key").on(table.assemblyId, table.componentKey),
    index("idx_components_assembly").on(table.assemblyId),
  ]
);

// 3. component_dependencies
export const componentDependencies = pgTable(
  "component_dependencies",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    assemblyId: uuid("assembly_id")
      .notNull()
      .references(() => assemblies.id, { onDelete: "cascade" }),
    sourceComponentId: uuid("source_component_id")
      .notNull()
      .references(() => components.id, { onDelete: "cascade" }),
    targetComponentId: uuid("target_component_id")
      .notNull()
      .references(() => components.id, { onDelete: "cascade" }),
    constraintKind: text("constraint_kind").notNull(),
    paramsJson: jsonb("params_json").$type<string[]>().notNull().default([]),
    minClearanceMm: doublePrecision("min_clearance_mm").notNull().default(0),
    toleranceMm: doublePrecision("tolerance_mm").notNull().default(0.05),
  },
  (table) => [
    index("idx_comp_deps_assembly_src").on(table.assemblyId, table.sourceComponentId),
    index("idx_comp_deps_assembly_tgt").on(table.assemblyId, table.targetComponentId),
  ]
);

// 5. change_requests (declared before revisions so revisions can reference it cleanly)
export const changeRequests = pgTable(
  "change_requests",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    assemblyId: uuid("assembly_id")
      .notNull()
      .references(() => assemblies.id, { onDelete: "cascade" }),
    title: text("title").notNull(),
    prompt: text("prompt").notNull(),
    requester: text("requester").notNull(),
    status: text("status").notNull().default("open"),
    allowedComponentsJson: jsonb("allowed_components_json").$type<string[]>().notNull().default([]),
    allowedParamsJson: jsonb("allowed_params_json").$type<string[]>().notNull().default([]),
    baseRevisionId: uuid("base_revision_id"),
    baseVersion: integer("base_version").notNull().default(1),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [
    index("idx_change_requests_assembly_created").on(table.assemblyId, table.createdAt.desc()),
    index("idx_change_requests_status").on(table.status),
  ]
);

// 6. revisions
export const revisions = pgTable(
  "revisions",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    assemblyId: uuid("assembly_id")
      .notNull()
      .references(() => assemblies.id, { onDelete: "cascade" }),
    parentRevisionId: uuid("parent_revision_id"),
    changeRequestId: uuid("change_request_id").references(() => changeRequests.id, {
      onDelete: "set null",
    }),
    version: integer("version").notNull().default(1),
    backend: text("backend").notNull().default("opencascade"),
    status: text("status").notNull().default("staged"),
    volumeMm3: doublePrecision("volume_mm3").notNull().default(0),
    massKg: doublePrecision("mass_kg").notNull().default(0),
    interferenceCount: integer("interference_count").notNull().default(0),
    validationPassed: boolean("validation_passed").notNull().default(false),
    stepPath: text("step_path"),
    stlPath: text("stl_path"),
    diffJson: jsonb("diff_json").$type<Record<string, unknown>>().notNull().default({}),
    createdBy: text("created_by").notNull().default("datum-agent"),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
    committedAt: timestamp("committed_at", { withTimezone: true }),
  },
  (table) => [
    index("idx_revisions_assembly_created").on(table.assemblyId, table.createdAt.desc()),
    index("idx_revisions_status_created").on(table.status, table.createdAt.desc()),
    index("idx_revisions_change_request").on(table.changeRequestId),
    index("idx_revisions_parent").on(table.parentRevisionId),
  ]
);

// 4. parameters
export const parameters = pgTable(
  "parameters",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    assemblyId: uuid("assembly_id")
      .notNull()
      .references(() => assemblies.id, { onDelete: "cascade" }),
    componentId: uuid("component_id")
      .notNull()
      .references(() => components.id, { onDelete: "cascade" }),
    revisionId: uuid("revision_id")
      .notNull()
      .references(() => revisions.id, { onDelete: "cascade" }),
    paramName: text("param_name").notNull(),
    value: doublePrecision("value").notNull(),
    unit: text("unit").notNull().default("mm"),
    minValue: doublePrecision("min_value").notNull(),
    maxValue: doublePrecision("max_value").notNull(),
    isProtected: boolean("is_protected").notNull().default(false),
    nativeDimName: text("native_dim_name"),
  },
  (table) => [
    uniqueIndex("uq_parameters_rev_comp_name").on(
      table.revisionId,
      table.componentId,
      table.paramName
    ),
    index("idx_parameters_assembly_rev").on(table.assemblyId, table.revisionId),
  ]
);

// 7. execution_runs
export const executionRuns = pgTable(
  "execution_runs",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    changeRequestId: uuid("change_request_id")
      .notNull()
      .references(() => changeRequests.id, { onDelete: "cascade" }),
    revisionId: uuid("revision_id").references(() => revisions.id, { onDelete: "set null" }),
    mode: text("mode").notNull().default("single_agent"),
    agentCount: integer("agent_count").notNull().default(1),
    status: text("status").notNull().default("running"),
    wallClockMs: integer("wall_clock_ms").notNull().default(0),
    modelCalls: integer("model_calls").notNull().default(0),
    tokenUsage: integer("token_usage").notNull().default(0),
    errorMessage: text("error_message"),
    startedAt: timestamp("started_at", { withTimezone: true }).notNull().defaultNow(),
    finishedAt: timestamp("finished_at", { withTimezone: true }),
  },
  (table) => [
    index("idx_execution_runs_cr").on(table.changeRequestId),
    index("idx_execution_runs_rev").on(table.revisionId),
  ]
);

// 8. validation_results
export const validationResults = pgTable(
  "validation_results",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    revisionId: uuid("revision_id")
      .notNull()
      .references(() => revisions.id, { onDelete: "cascade" }),
    checkName: text("check_name").notNull(),
    category: text("category").notNull(),
    passed: boolean("passed").notNull(),
    expectedVal: text("expected_val").notNull(),
    actualVal: text("actual_val").notNull(),
    tolerance: doublePrecision("tolerance"),
    detail: text("detail").notNull().default(""),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [
    index("idx_validation_results_rev_cat").on(table.revisionId, table.category),
    index("idx_validation_results_rev_passed").on(table.revisionId, table.passed),
  ]
);

// 9. audit_events (append-only hash-chained ledger enforced by PL/pgSQL trigger)
export const auditEvents = pgTable(
  "audit_events",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    seq: bigint("seq", { mode: "number" })
      .notNull()
      .default(sql`nextval('audit_events_seq_seq'::regclass)`),
    assemblyId: uuid("assembly_id")
      .notNull()
      .references(() => assemblies.id, { onDelete: "cascade" }),
    revisionId: uuid("revision_id").references(() => revisions.id, { onDelete: "set null" }),
    taskId: text("task_id").notNull(),
    actor: text("actor").notNull(),
    toolName: text("tool_name").notNull(),
    resource: text("resource").notNull(),
    operation: text("operation").notNull(),
    verdict: text("verdict").notNull(),
    policyName: text("policy_name").notNull(),
    reasoning: text("reasoning").notNull().default(""),
    payloadJson: jsonb("payload_json").$type<Record<string, unknown>>().notNull().default({}),
    prevHash: text("prev_hash").notNull(),
    entryHash: text("entry_hash").notNull(),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [
    index("idx_audit_events_assembly_created").on(table.assemblyId, table.createdAt.desc()),
    index("idx_audit_events_assembly_seq").on(table.assemblyId, table.seq.desc()),
    index("idx_audit_events_revision_created").on(table.revisionId, table.createdAt.desc()),
  ]
);

// 10. review_decisions
export const reviewDecisions = pgTable(
  "review_decisions",
  {
    id: uuid("id").defaultRandom().primaryKey(),
    revisionId: uuid("revision_id")
      .notNull()
      .references(() => revisions.id, { onDelete: "cascade" }),
    changeRequestId: uuid("change_request_id").references(() => changeRequests.id, {
      onDelete: "set null",
    }),
    reviewer: text("reviewer").notNull(),
    decision: text("decision").notNull(),
    comment: text("comment").notNull().default(""),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [
    index("idx_review_decisions_rev_created").on(table.revisionId, table.createdAt.desc()),
  ]
);

// 11. outbox_events (transactional outbox powering Go Exchange SSE streaming)
export const outboxEvents = pgTable(
  "outbox_events",
  {
    id: bigserial("id", { mode: "number" }).primaryKey(),
    eventType: text("event_type").notNull(),
    aggregateId: uuid("aggregate_id").notNull(),
    payloadJson: jsonb("payload_json").$type<Record<string, unknown>>().notNull().default({}),
    publishedAt: timestamp("published_at", { withTimezone: true }),
    createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  },
  (table) => [index("idx_outbox_events_created").on(table.createdAt.desc())]
);

// Drizzle Relations
export const assembliesRelations = relations(assemblies, ({ many }) => ({
  components: many(components),
  dependencies: many(componentDependencies),
  revisions: many(revisions),
  changeRequests: many(changeRequests),
  auditEvents: many(auditEvents),
}));

export const componentsRelations = relations(components, ({ one, many }) => ({
  assembly: one(assemblies, {
    fields: [components.assemblyId],
    references: [assemblies.id],
  }),
  parameters: many(parameters),
}));

export const revisionsRelations = relations(revisions, ({ one, many }) => ({
  assembly: one(assemblies, {
    fields: [revisions.assemblyId],
    references: [assemblies.id],
  }),
  changeRequest: one(changeRequests, {
    fields: [revisions.changeRequestId],
    references: [changeRequests.id],
  }),
  parameters: many(parameters),
  validationResults: many(validationResults),
  reviewDecisions: many(reviewDecisions),
}));

// Exported inferred types
export type Assembly = typeof assemblies.$inferSelect;
export type NewAssembly = typeof assemblies.$inferInsert;
export type Component = typeof components.$inferSelect;
export type ComponentDependency = typeof componentDependencies.$inferSelect;
export type Parameter = typeof parameters.$inferSelect;
export type ChangeRequest = typeof changeRequests.$inferSelect;
export type Revision = typeof revisions.$inferSelect;
export type ExecutionRun = typeof executionRuns.$inferSelect;
export type ValidationResult = typeof validationResults.$inferSelect;
export type AuditEvent = typeof auditEvents.$inferSelect;
export type ReviewDecision = typeof reviewDecisions.$inferSelect;
export type OutboxEvent = typeof outboxEvents.$inferSelect;
