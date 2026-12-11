export interface ReviewQueueItem {
  revision_id: string;
  assembly_id: string;
  assembly_slug: string;
  assembly_name: string;
  assembly_family: string;
  assembly_backend: string;
  assembly_current_version: number;
  assembly_current_revision_id: string | null;
  parent_revision_id: string | null;
  revision_version: number;
  revision_backend: string;
  revision_status: string;
  volume_mm3: number;
  mass_kg: number;
  interference_count: number;
  validation_passed: boolean;
  created_by: string;
  revision_created_at: string;
  change_request_id: string | null;
  change_request_title: string | null;
  change_request_requester: string | null;
  change_request_status: string | null;
  change_request_base_version: number | null;
  failed_validation_count: number;
  total_validation_count: number;
  revision_auth_denial_count: number;
  latest_auth_denial_at: string | null;
  latest_auth_denial_policy: string | null;
  latest_auth_denial_reason: string | null;
  latest_auth_denial_actor: string | null;
  assembly_block_count?: number;
}

export interface AssemblySummaryItem {
  id: string;
  slug: string;
  name: string;
  family: string;
  backend: string;
  source_path: string | null;
  current_revision_id: string | null;
  current_version: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ComponentItem {
  id: string;
  assembly_id: string;
  component_key: string;
  name: string;
  owner_group: string;
  material: string;
  metadata_json: Record<string, unknown>;
}

export interface DependencyEdgeItem {
  id: string;
  source_component_id: string;
  source_key: string;
  target_component_id: string;
  target_key: string;
  constraint_kind: string;
  params_json: string[];
  min_clearance_mm: number;
  tolerance_mm: number;
}

export interface RevisionLineageItem {
  revision_id: string;
  assembly_id: string;
  assembly_slug: string;
  assembly_name: string;
  parent_revision_id: string | null;
  parent_version: number | null;
  change_request_id: string | null;
  change_request_title: string | null;
  version: number;
  backend: string;
  status: string;
  volume_mm3: number;
  mass_kg: number;
  volume_delta_mm3: number;
  mass_delta_kg: number;
  interference_count: number;
  validation_passed: boolean;
  passed_checks: number;
  total_checks: number;
  check_pass_ratio: number;
  latest_review_decision: string | null;
  latest_reviewer: string | null;
  latest_review_comment: string | null;
  latest_review_at: string | null;
  step_path: string | null;
  stl_path: string | null;
  created_by: string;
  created_at: string;
  committed_at: string | null;
  is_current_head: boolean;
}

export interface ParameterDiffRow {
  revision_id: string;
  parent_revision_id: string | null;
  assembly_id: string;
  component_id: string;
  component_key: string;
  component_name: string;
  owner_group: string;
  param_name: string;
  qualified_name: string;
  unit: string;
  before_value: number | null;
  after_value: number;
  delta_value: number;
  is_changed: boolean;
  min_value: number;
  max_value: number;
  within_bounds: boolean;
  is_protected: boolean;
  protected_violated: boolean;
  native_dim_name: string | null;
}

export interface ValidationCheckRow {
  id: string;
  revision_id: string;
  check_name: string;
  category: string;
  passed: boolean;
  expected_val: string;
  actual_val: string;
  tolerance: number | null;
  detail: string;
  created_at: string;
}

export interface ImpactNodeItem {
  component_id: string;
  component_key: string;
  component_name: string;
  owner_group: string;
  material: string;
  depth: number;
  constraint_kind: string;
  min_clearance_mm: number;
  tolerance_mm: number;
  impact_path: string[];
  via_params: string[];
}

export interface AuditSummaryRow {
  assembly_id: string;
  actor: string;
  policy_name: string;
  allow_count: number;
  block_count: number;
  escalate_count: number;
  total_events: number;
  last_event_at: string;
}

export interface AuditEventRow {
  id: string;
  seq: number;
  assembly_id: string;
  revision_id: string | null;
  task_id: string;
  actor: string;
  tool_name: string;
  resource: string;
  operation: string;
  verdict: string;
  policy_name: string;
  reasoning: string;
  payload_json: Record<string, unknown>;
  prev_hash: string;
  entry_hash: string;
  created_at: string;
}

export interface ExecutionRunRow {
  id: string;
  change_request_id: string;
  revision_id: string | null;
  mode: string;
  agent_count: number;
  status: string;
  wall_clock_ms: number;
  model_calls: number;
  token_usage: number;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface ChangeRequestRow {
  id: string;
  assembly_id: string;
  title: string;
  prompt: string;
  requester: string;
  status: string;
  allowed_components_json: string[];
  allowed_params_json: string[];
  base_revision_id: string | null;
  base_version: number;
  created_at: string;
}
