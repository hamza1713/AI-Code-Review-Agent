// TypeScript interfaces for Code Review Agent UI

export type Severity = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
export type RuleSeverity = 'BLOCKING' | 'WARNING' | 'INFO';
export type Verdict = 'APPROVE' | 'REQUEST CHANGES' | 'ESCALATE' | 'COMMENT';
export type FindingLifecycleStatus = 'NEW' | 'RESOLVED' | 'REGRESSED' | 'SUPPRESSED';

export interface SastFinding {
  finding_id?: string;
  pr_id?: string;
  publication_status: string;
  publication_reasons?: string[];
  blocking: boolean;
  evidence_grade: "HEURISTIC" | "REPRODUCED";
  evidence_provenance: Record<string, unknown>;
  rule_id: string;
  cwe: string;
  description: string;
  severity: Severity;
  file_path: string;
  line_number: number;
  snippet?: string;
  fix_recommendation: string;
  fingerprint?: string;
  analyzer_source?: string;
  lifecycle_status?: FindingLifecycleStatus;
}

export interface RuleViolation {
  rule_id: string;
  rule_name: string;
  severity: RuleSeverity;
  file_path: string;
  line_number: number;
  description: string;
  suggested_fix: string;
  snippet?: string;
  fingerprint?: string;
}

export interface InlineComment {
  path: string;
  line: number;
  side: string;
  severity: string;
  comment_body: string;
  why?: string;
  suggestion_code?: string;
  fingerprint?: string;
  analyzer_source?: string;
  lifecycle_status?: FindingLifecycleStatus;
}

export interface CrossFileImpactSummary {
  available: boolean;
  is_python: boolean;
  message: string;
  impacted_callers: Record<string, string[]>;
  taint_path?: string[];
  taint_source?: string;
  taint_sink?: string;
}

export interface SupplyChainAudit {
  scanned_manifests: string[];
  hallucinated_packages: string[];
  typosquats: string[];
  malicious_packages: string[];
  is_clean: boolean;
}

export interface TrojanSourceAudit {
  unicode_bidi_clean: boolean;
  zero_width_clean: boolean;
  canary_status: 'VERIFIED' | 'TAMPERED';
  flagged_count: number;
}

export interface AICodeDefectsAudit {
  unawaited_async: number;
  blocking_sync_calls: number;
  hollow_stubs: number;
  contract_drift: number;
}

export interface AdversarialConsensusAudit {
  primary_model: string;
  critic_model: string;
  agreement_score: number;
  status: 'CONSENSUS_AGREED' | 'ADVERSARIAL_DIVERGENCE' | 'UNVERIFIED';
  critic_verdict: string;
  divergence_reasoning?: string;
}

export interface AIThreatAudit {
  supply_chain: SupplyChainAudit;
  trojan_source: TrojanSourceAudit;
  ai_code_defects: AICodeDefectsAudit;
  consensus?: AdversarialConsensusAudit;
  receipt_hash?: string;
}

export interface TelemetryMetrics {
  duration_seconds: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number | null;
  token_usage_source?: string;
  cost_source?: string;
  pricing_as_of?: string | null;
  model_used: string;
  models_used?: string[];
  fallback_used?: boolean;
  sast_findings_count: number;
  rule_violations_count: number;
  inline_comments_count: number;
  final_verdict: string;
}

export interface TraceNode {
  id: string;
  title: string;
  stage: string;
  agent_name?: string | null;
  status: 'RUNNING' | 'COMPLETED' | 'FAILED' | 'SKIPPED';
  started_at: number;
  ended_at?: number | null;
  duration_ms?: number | null;
  details?: Record<string, unknown>;
  children?: TraceNode[];
}

export interface TraceData {
  trace_id: string;
  started_at: number;
  duration_ms: number;
  nodes: TraceNode[];
}

export interface ReviewAPIResponse {
  reviewer_profile_id?: string | null;
  reviewer_profile?: { model: string; application_commit: string } | null;
  input_snapshot_hash?: string | null;
  file_coverage?: { path: string; status: string; reason: string; sha256?: string | null }[];
  findings: SastFinding[];
  reconciled_findings?: SastFinding[];
  analysis_complete: boolean;
  analyzer_status: Record<string, string>;
  analyzed_commit?: string;
  verdict: string;
  confidence_score: number;
  summary: string;
  full_report?: string | null;
  pattern_findings_label: string;
  pattern_findings: SastFinding[];
  governance_violations: RuleViolation[];
  cross_file_impact: CrossFileImpactSummary;
  ticket_compliance?: any | null;
  generated_unit_tests?: string | null;
  test_execution?: { executed: boolean; status: string; evidence_badge: string; summary_message: string } | null;
  inline_comments: InlineComment[];
  telemetry?: TelemetryMetrics | null;
  trace?: TraceData | null;
  reviewed_diff?: string | null;
  scope_note: string;
  ai_threat_audit?: AIThreatAudit | null;
  canary_verified?: boolean | null;
}

export interface WebhookJob {
  job_id: string;
  pr_identifier: string;
  status: 'QUEUED' | 'PROCESSING' | 'COMPLETED' | 'FAILED' | 'RETRYING' | 'CANCELLED' | 'RECONCILIATION_REQUIRED';
  created_at: string | number;
  updated_at?: string | number | null;
  started_at?: string | number | null;
  completed_at?: string | number | null;
  attempts?: number;
  max_retries?: number;
  retry_count?: number;
  last_error?: string | null;
  error_message?: string | null;
  payload?: Record<string, unknown>;
  result?: Record<string, unknown> | null;
  worker_id?: string | null;
  current_stage?: string | null;
  stage_progress?: number | null;
  priority?: number | null;
}

export interface QueueMetrics {
  queued: number;
  processing: number;
  retrying: number;
  completed: number;
  failed: number;
  cancelled: number;
  total: number;
  active_workers: number;
  avg_duration_seconds: number;
}

export interface HealthStatus {
  status: string;
  service: string;
  version: string;
  queue: {
    queued: number;
    processing: number;
    retrying?: number;
    active_workers?: number;
  };
}
