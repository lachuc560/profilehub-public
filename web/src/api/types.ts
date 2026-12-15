/*
 * API shapes for /api/v1 (control plane M1 + M2 runtime). Mirrors
 * backend/profilehub/api/app.py and backend/profilehub/services/*.py.
 * Timestamps are ISO 8601 strings; ids are UUID strings.
 */

export type Uuid = string;
export type IsoDateTime = string;

// --- errors ------------------------------------------------------------------

export type ErrorAction =
  | "login"
  | "close_first"
  | "contact_admin"
  | "choose_other_proxy"
  | "wait_for_m2"
  | "reload"
  | "enroll_mfa"
  | "verify_mfa"
  | "wait"
  | "open_existing"
  | "unassign"
  | "wait_for_m3";

export interface ApiErrorBody {
  code: string;
  message: string;
  action?: ErrorAction | string;
  /** Extra scalar fields some errors carry (e.g. existing_id, permission). */
  [extra: string]: string | number | boolean | undefined;
}

export interface ApiErrorEnvelope {
  error: ApiErrorBody;
}

// --- auth --------------------------------------------------------------------

export type Role = "admin" | "staff";

export interface MeOperator {
  id: Uuid;
  name: string;
  email: string;
  role: Role;
}

export interface MfaStatus {
  passed: boolean;
  enabled: boolean;
  required: boolean;
}

export interface Me {
  operator: MeOperator;
  mfa: MfaStatus;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface MfaCodeRequest {
  code: string;
}

/** Returned once by POST /auth/mfa/enroll. Never persist or log it. */
export interface MfaEnrollment {
  seed: string;
  otpauth_uri: string;
}

export interface OkResponse {
  ok: boolean;
}

// --- meta --------------------------------------------------------------------

export type EngineId = "fingerprint_chromium" | "shardx_chromium" | "aliasmode_chromium" | "aliasmode_firefox" | "chromaphore_chromium";
export type Readiness = "experimental" | "dev_verified" | "qualified";
export type Arch = "amd64" | "arm64";

export interface EngineInfo {
  engine: EngineId;
  label: string;
  build_id: string;
  browser_version: string;
  readiness: Readiness;
  enabled_for_new: boolean;
  arches: Arch[];
  notes: string | null;
  /** "profiles": account profiles; "scraping": kept for scraping, not offered for new profiles. */
  role: "profiles" | "scraping";
}

export interface Meta {
  engines: EngineInfo[];
  allow_experimental_engines: boolean;
  /** True when at least one worker polled recently. */
  runtime_available: boolean;
  /** Free runtime slots on online workers, system wide. */
  free_slots: number;
  phase: string;
  has_fixture_data: boolean;
  environment: string;
}

// --- profiles ----------------------------------------------------------------

export type LifecycleState =
  | "maintenance"
  | "ready"
  | "starting"
  | "running"
  | "closing"
  | "recovery_required"
  | "sync_error"
  | "conflict"
  | "binding_conflict"
  | "runtime_incompatible";

export const LIFECYCLE_STATES: readonly LifecycleState[] = [
  "maintenance",
  "ready",
  "starting",
  "running",
  "closing",
  "recovery_required",
  "sync_error",
  "conflict",
  "binding_conflict",
  "runtime_incompatible",
];

export type PendingOperation = "initial" | "import" | "restore" | "recovery";
export type TargetOs = "windows" | "macos" | "linux";
export type Brand = "Chrome" | "Edge";

/** Device presets (GET /device-catalog, backend engines/devices.py). */
export type DeviceKindId = "laptop" | "office" | "highend";

export interface DeviceSpec {
  kind: DeviceKindId;
  screen: { width: number; height: number };
  cores: number;
  /** Camoufox only (GPU key of the OS); fingerprint-chromium derives its GPU from the seed. */
  gpu: string | null;
  /** fingerprint-chromium only (client hints platformVersion). */
  os_version: string | null;
}

export interface DeviceKind {
  id: DeviceKindId;
  label: string;
  hint: string;
  weight: number;
  screens: { width: number; height: number; weight: number }[];
  cores: { value: number; weight: number }[];
  gpus: { id: string; weight: number }[];
}

export interface DeviceCatalogOs {
  kinds: DeviceKind[];
  gpus: Record<string, { label: string; vendor: string; renderer: string }>;
  os_versions: { id: string; label: string; weight: number }[];
}

export interface DeviceCatalog {
  os: Record<TargetOs, DeviceCatalogOs>;
  /** What each engine pins: "screen" | "cores" | "gpu" | "os_version". */
  pins: Record<EngineId, string[]>;
  /** Most CPUs an online worker of the engine has; null = unknown. */
  max_cores: Record<EngineId, number | null>;
}

export type ProfileSort =
  | "name"
  | "-name"
  | "updated"
  | "-updated"
  | "last_commit"
  | "-last_commit"
  | "state"
  | "engine"
  | "created"
  | "-created";

/** Quick views (GET /profiles?view=…, counts in GET /profiles/overview). */
export type ProfileView = "all" | "mine" | "running" | "attention" | "initializing" | "no_proxy" | "needs_login";

export const PROFILE_VIEWS: readonly ProfileView[] = ["all", "mine", "running", "attention", "needs_login", "initializing", "no_proxy"];

export interface NamedRef {
  id: Uuid;
  name: string;
}

/** Last proxy check that really ran (S1.2); null until the probe exists. */
export interface ProfileProxyCheck {
  ok: boolean;
  at: IsoDateTime;
  country: string | null;
}

export interface ProfileProxyRef {
  id: Uuid;
  label: string;
  display: string;
  protocol?: ProxyProtocol;
  /** Expected country (ISO 3166-1 alpha-2) set by an admin, not measured. */
  country?: string | null;
  exit_policy?: ExitPolicy;
  last_check?: ProfileProxyCheck | null;
}

/** Account bound to a profile, as shown in list rows (no secrets, no flags). */
export interface ProfileAccountRef {
  id: Uuid;
  platform: string;
  handle: string;
  /** Operator label (not verified); null = nobody marked it yet. */
  login_state: LoginState | null;
}

export interface ProfilePermissions {
  can_view: boolean;
  can_run: boolean;
  can_view_credentials: boolean;
  can_edit_config: boolean;
  can_export_session: boolean;
}

/** ADR-006: "desktop" runs on a person's own Mac / PC; "server" on the worker pool. */
export type RuntimeMode = "server" | "desktop";

export interface HomeMachineRef {
  id: string;
  host_os: TargetOs;
  owner: NamedRef;
}

/** GET /machines: desktop machines (mine; an admin sees everyone's). */
export interface HostTelemetry {
  sampled_at: IsoDateTime;
  hostname?: string;
  platform?: string;
  uptime_s?: number;
  cpu_percent: number;
  cpu_count_logical?: number;
  cpu_count_physical?: number;
  memory_total_bytes: number;
  memory_used_bytes: number;
  memory_available_bytes: number;
  memory_percent: number;
  disk_path?: string;
  disk_total_bytes: number;
  disk_used_bytes: number;
  disk_free_bytes: number;
  disk_percent: number;
  runtimes?: {
    runtime_id: string;
    profile_id?: string;
    profile_name?: string;
    engine?: string;
    pid_count: number;
    rss_bytes: number;
    cpu_percent: number;
  }[];
}

export interface TelemetrySample {
  t: IsoDateTime;
  cpu_percent: number;
  memory_percent: number;
  disk_percent: number;
  active_runtimes: number;
}

export interface MonitorAlert {
  level: "warning" | "danger";
  metric: "cpu" | "memory" | "disk";
  message: string;
}

export interface MonitorAgent {
  id: string;
  host_os: TargetOs;
  arch: string;
  cpu_count: number | null;
  worker_class: string | null;
  capacity_slots: number | null;
  active_runtimes: number;
  owner: NamedRef | null;
  online: boolean;
  engines: EngineId[];
  last_seen_at: IsoDateTime;
  telemetry_at: IsoDateTime | null;
  telemetry: HostTelemetry | null;
  history: TelemetrySample[];
  alerts: MonitorAlert[];
}

export interface MonitorRuntimeUsage {
  runtime_id: Uuid;
  profile_id: Uuid;
  profile_name: string;
  engine: EngineId;
  worker_id: string;
  holder_name: string | null;
  started_at: IsoDateTime;
  pid_count: number | null;
  rss_bytes: number | null;
  cpu_percent: number | null;
}

export interface SystemMonitorResponse {
  sampled_at: IsoDateTime;
  summary: {
    agents_total: number;
    agents_online: number;
    active_runtimes: number;
    capacity_slots: number;
    avg_cpu_percent: number;
    avg_memory_percent: number;
    max_disk_percent: number;
    alerts_count: number;
  };
  control_plane: {
    metrics: HostTelemetry;
    history: TelemetrySample[];
    alerts: MonitorAlert[];
  };
  agents: MonitorAgent[];
  runtimes: MonitorRuntimeUsage[];
}

export interface Machine {
  id: string;
  host_os: TargetOs;
  arch: string;
  cpu_count: number | null;
  owner: NamedRef | null;
  mine: boolean;
  shared?: boolean;
  online: boolean;
  has_engine: boolean;
  has_shardx?: boolean;
  worker_class?: string;
  capacity_slots?: number;
  engines?: EngineId[];
  active_runtimes?: number;
  live_tokens?: number;
  last_seen_at: IsoDateTime;
  telemetry?: HostTelemetry | null;
  telemetry_at?: IsoDateTime | null;
  profiles: number;
}

export interface WorkerCredential {
  id: Uuid;
  worker_id: string;
  owner: NamedRef | null;
  created_by_name: string | null;
  created_at: IsoDateTime;
  revoked_at: IsoDateTime | null;
  active: boolean;
}

export interface MachinesResponse {
  machines: Machine[];
  credentials?: WorkerCredential[];
}

export interface WorkerTokenCreateRequest {
  worker_id: string;
  owner_operator_id?: Uuid | null;
}

export interface WorkerTokenCreateResponse {
  worker_id: string;
  token: string;
  owner_operator_id: string | null;
}

/** A cookie file waiting for the profile's next start (POST /profiles/{id}/cookies/import). */
export interface CookieImport {
  id: Uuid;
  count: number;
  domains: string[];
  created_at: IsoDateTime;
  created_by: string | null;
  applied_at: IsoDateTime | null;
}

/** Playwright cookie shape (also what Cookie-Editor and most tools import). */
export interface CookieExport {
  profile: { id: Uuid; name: string };
  exported_at: number;
  format: "playwright";
  rev: number | null;
  cookies: Record<string, unknown>[];
}

export interface ProfileImportResponse {
  profile: ProfileDetail;
  warnings: string[];
  session_imported: boolean;
  proxy_imported: boolean;
}

/** The persona a profile presents: the noise seed plus the specs a site reads (P1). */
export interface ProfileFingerprint {
  /** null until the identity is generated (the profile is still waiting for a worker). */
  hash: string | null;
  short: string;
  seed: number | null;
  specs: {
    engine?: string;
    os?: TargetOs;
    locale?: string;
    timezone?: string;
    brand?: string;
    platform_version?: string;
    cores?: number;
    screen?: { width?: number | null; height?: number | null } | null;
    user_agent?: string;
    /** ShardX only: which captured device this profile claims (e.g. win-rtx4070super). */
    persona?: string | null;
    gpu?: string | null;
  };
  coarse_key: string | null;
}

export interface ProfileSummary {
  id: Uuid;
  name: string;
  /** Trang mở sẵn (http/https, max 10). */
  start_urls: string[];
  runtime_mode: RuntimeMode;
  /** The only machine that opens a desktop profile. */
  home_machine: HomeMachineRef | null;
  engine: EngineId;
  engine_label: string;
  engine_build_id: string;
  engine_readiness: Readiness;
  target_os: TargetOs;
  group: NamedRef | null;
  tags: string[];
  note: string;
  assignee: NamedRef | null;
  proxy: ProfileProxyRef | null;
  /** One seed per profile, unique in the workspace; null for very old rows. */
  fingerprint?: ProfileFingerprint | null;
  accounts?: ProfileAccountRef[];
  state: LifecycleState;
  pending_operation: PendingOperation | null;
  state_reason: string | null;
  head_rev: number | null;
  last_commit_at: IsoDateTime | null;
  /** The person whose open started the live runtime; null when none is live. */
  holder: NamedRef | null;
  fixture: boolean;
  identity_version: number | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  deleted_at: IsoDateTime | null;
  permissions: ProfilePermissions | null;
  /** Desktop profile that follows me between my machines, same OS, same identity. */
  roaming?: boolean;
  /** No proxy on purpose: launches go straight out (audited). */
  allow_direct_egress?: boolean;
  /** Admin only: open this ShardX profile on a host whose OS is not the persona's. */
  allow_host_drift?: boolean;
  /** True when a non-admin operator created this profile for themselves. */
  self_owned?: boolean;
}

export type StateCounts = Partial<Record<LifecycleState, number>>;

export interface ProfileListResponse {
  items: ProfileSummary[];
  total: number;
  page: number;
  page_size: number;
  state_counts: StateCounts;
}

export interface ProfileListParams {
  q?: string;
  view?: ProfileView;
  engine?: EngineId;
  state?: LifecycleState;
  group_id?: Uuid;
  ungrouped?: boolean;
  assignee_id?: Uuid;
  tag?: string;
  platform?: string;
  target_os?: TargetOs;
  trash?: boolean;
  sort?: ProfileSort;
  page?: number;
  page_size?: number;
}

export interface Geolocation {
  latitude: number;
  longitude: number;
  accuracy: number;
}

export interface IdentityRequest {
  target_os: TargetOs;
  locale: string;
  timezone: string;
  geolocation: Geolocation | null;
  brand?: Brand;
  device?: DeviceSpec | null;
}

export interface IdentityHeadline {
  user_agent: string | null;
  platform: string | null;
  screen: string | null;
  cores: number | null;
  webgl?: string | null;
  brand?: string | null;
  os_version?: string | null;
}

export interface IdentitySummary {
  version: number;
  engine_build_id: string;
  target_os: TargetOs;
  locale: string;
  timezone: string;
  geolocation: Geolocation | null;
  checksum: string;
  created_at: IsoDateTime;
  headline: IdentityHeadline;
}

export interface ProfileDetail extends ProfileSummary {
  permissions: ProfilePermissions;
  identity_request: IdentityRequest;
  identity: IdentitySummary | null;
}

export interface ProfileBatchItem {
  name: string;
  proxy_text?: string;
  proxy_country?: string;
  locale?: string;
  timezone?: string;
  geolocation?: Geolocation;
  device?: DeviceSpec;
}

/** POST /profiles/batch: all or none; each profile is checked like a single create. */
export interface ProfileBatchRequest {
  engine: EngineId;
  target_os: TargetOs;
  locale: string;
  timezone: string;
  geolocation?: Geolocation;
  brand?: Brand;
  group_id?: Uuid;
  tags: string[];
  note: string;
  assignee_id?: Uuid;
  exit_policy?: ExitPolicy;
  proxy_country?: string;
  start_urls?: string[];
  runtime_mode?: RuntimeMode;
  home_worker_id?: string;
  /** No proxy on purpose: every profile of the batch goes straight to the network. */
  allow_direct_egress?: boolean;
  /** Make the identity now: Ready when the call returns. */
  initialize_now?: boolean;
  items: ProfileBatchItem[];
}

export interface ProfileBatchResponse {
  count: number;
  created: { id: Uuid; name: string }[];
}

export interface ProfileCreateRequest {
  name: string;
  engine: EngineId;
  target_os: TargetOs;
  locale: string;
  timezone: string;
  geolocation?: Geolocation;
  brand?: Brand;
  device?: DeviceSpec;
  start_urls?: string[];
  group_id?: Uuid;
  tags: string[];
  note: string;
  assignee_id?: Uuid;
  proxy_id?: Uuid;
  /** No proxy on purpose: the launch goes straight to the network (audited). */
  allow_direct_egress?: boolean;
  /** Desktop profile that follows me between my machines with the same OS. */
  roaming?: boolean;
  runtime_mode?: RuntimeMode;
  home_worker_id?: string;
  /** Marketplace bundle; the server fills whatever the request leaves empty. */
  preset?: string;
  /** Make the identity now: Ready when the call returns. */
  initialize_now?: boolean;
}

export interface ProfilePatchRequest {
  name?: string;
  tags?: string[];
  note?: string;
  /** Admin only, audited with the old and new value (see services/profiles.py). */
  allow_direct_egress?: boolean;
  roaming?: boolean;
  allow_host_drift?: boolean;
  /** Trang mở sẵn: opened as tabs at every start. */
  start_urls?: string[];
  /** Admin only. null clears. */
  group_id?: Uuid | null;
  /** Admin only. null clears. */
  assignee_id?: Uuid | null;
}

// --- runtime: open / close / queue (M2) -------------------------------------------

export type LeaseState = "starting" | "active" | "closing" | "expired";

/** A waiting open; `position` counts every queued request, oldest first. */
export interface RuntimeQueued {
  request_id: Uuid;
  position: number;
  since: IsoDateTime;
  operator_id: Uuid;
}

/** The live runtime (no stop proof yet). */
export interface RuntimeInfo {
  id: Uuid;
  worker_id: string;
  state: string;
  started_at: IsoDateTime | null;
  lease: LeaseState | null;
  /** A stop was sent and the worker has not acknowledged it yet. */
  closing_requested: boolean;
  worker_online?: boolean;
  remote_ready?: boolean;
  holder: NamedRef | null;
}

/** POST /profiles/{id}/open|close, GET /profiles/{id}/runtime. */
export interface RuntimeStatus {
  profile_id: Uuid;
  state: LifecycleState;
  queued: RuntimeQueued | null;
  runtime: RuntimeInfo | null;
}

export interface MyRuntimeItem {
  id: Uuid;
  name: string;
  engine: EngineId;
  lifecycle_state: LifecycleState;
  /** Set for a live runtime; null while the open waits for a slot. */
  runtime_id: Uuid | null;
  started_at: IsoDateTime | null;
  queued_since: IsoDateTime | null;
  remote_ready?: boolean;
}

export interface RuntimeQuota {
  limit: number;
  /** live + queued */
  used: number;
  live: number;
  queued: number;
}

/** GET /runtimes/mine */
export interface MyRuntimes {
  items: MyRuntimeItem[];
  quota: RuntimeQuota;
  free_slots: number;
  workers_online: number;
}

/** POST /runtimes/heartbeat: how many of my live runtimes were marked in use. */
export interface RuntimeHeartbeat {
  runtimes: number;
}

/** Admin: accept the last committed save (later changes are lost). */
export interface AcceptHeadRequest {
  note: string;
}

/** Admin: the worker that ran the runtime is really powered off. */
export interface PowerOffProofRequest {
  provider_record: string;
}

// --- overview + bulk ------------------------------------------------------------

export interface OverviewGroup {
  id: Uuid;
  name: string;
  count: number;
}

export interface ProfilesOverview {
  views: Record<ProfileView, number>;
  groups: OverviewGroup[];
  ungrouped: number;
  engines: Partial<Record<EngineId, number>>;
  platforms: { platform: string; count: number }[];
  tags: { tag: string; count: number }[];
  /** null for staff (no trash access). */
  trash: number | null;
}

export type BulkAction = "move_group" | "add_tags" | "remove_tags" | "set_assignee" | "delete" | "restore" | "purge";

export const BULK_MAX = 100;

export interface BulkRequest {
  ids: Uuid[];
  action: BulkAction;
  params: { group_id?: Uuid | null; tags?: string[]; assignee_id?: Uuid | null };
}

export interface BulkResultRow {
  id: Uuid;
  ok: boolean;
  code?: string;
  message?: string;
}

export interface BulkResponse {
  action: BulkAction;
  ok: number;
  failed: number;
  results: BulkResultRow[];
}

export type AuditResult = "ok" | "denied" | "error";
export type ActorKind = "operator" | "system" | "agent" | "cli";

/** JSON details stored with an audit event (secrets already redacted server-side). */
export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

export interface ProfileAuditItem {
  id: number;
  at: IsoDateTime;
  action: string;
  result: AuditResult;
  details: Record<string, JsonValue>;
  actor_name: string | null;
  actor_kind: ActorKind;
}

export interface ProfileAuditResponse {
  items: ProfileAuditItem[];
}

// --- proxies -----------------------------------------------------------------

export type ProxyProtocol = "http" | "https" | "socks5";
export type ExitPolicy = "static_ip" | "country" | "sticky_unpinned";
/** What the vendor sold. Rotation is a property of the endpoint, never something
 * the tool does to a live profile (docs/HANDOFF.md §7). */
export type ProxyKind = "unknown" | "datacenter" | "isp" | "residential" | "mobile";
export type ProxyRotation = "static" | "sticky" | "rotating";

export interface ProxyCheck {
  ok: boolean;
  exit_ip: string | null;
  country: string | null;
  timezone?: string | null;
  latency_ms: number | null;
  error_code: string | null;
  checked_at: IsoDateTime;
}

/** Something the pairing or the endpoint itself gets wrong (shown, never hidden). */
export interface ProxyWarning {
  code: string;
  message: string;
}

export interface Proxy {
  id: Uuid;
  label: string;
  protocol: ProxyProtocol;
  host: string;
  port: number;
  display: string;
  username: string | null;
  has_password: boolean;
  exit_policy: ExitPolicy;
  kind: ProxyKind;
  rotation: ProxyRotation;
  provider: string;
  expires_at: IsoDateTime | null;
  fail_streak: number;
  expected_country: string | null;
  note: string;
  fixture: boolean;
  assigned_profile: (NamedRef & { state?: string }) | null;
  last_check: ProxyCheck | null;
  warnings: ProxyWarning[];
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
}

export interface ProxyListResponse {
  items: Proxy[];
  total: number;
  page: number;
  page_size: number;
}

export interface ProxyListParams {
  q?: string;
  assigned?: boolean;
  page?: number;
  page_size?: number;
}

/** Either `text` (pasted line) or the separate fields. `password` is write-only. */
export interface ProxyCreateRequest {
  text?: string;
  protocol?: ProxyProtocol;
  host?: string;
  port?: number;
  username?: string;
  password?: string;
  label?: string;
  exit_policy?: ExitPolicy;
  expected_country?: string;
  note?: string;
  provider?: string;
  kind?: ProxyKind;
  rotation?: ProxyRotation;
  expires_at?: string;
}

/** A marketplace bundle (GET /presets): OS, brand, place, screen class, start URLs. */
export interface MarketplacePreset {
  id: string;
  label: string;
  platform: string;
  target_os: TargetOs;
  locale: string;
  timezone: string;
  device_kind: DeviceKindId;
  brand: Brand;
  platform_version: string;
  screen_hint: string;
  start_urls: string[];
  tags: string[];
  note: string;
}

export interface ProxyCheckManyResult {
  items: { id: Uuid; ok: boolean; message?: string; error?: string }[];
}

export interface ProxyAssignResult {
  items: { profile_id: Uuid; profile?: string; ok: boolean; proxy?: NamedRef; error?: string }[];
  assigned: number;
}

// --- operators, groups, grants ------------------------------------------------

/** Admin view of an operator. */
export interface Operator {
  id: Uuid;
  email: string;
  name: string;
  role: Role;
  mfa_enabled: boolean;
  mfa_required: boolean;
  max_runtimes: number;
  disabled: boolean;
  created_at: IsoDateTime;
}

/** Staff only receive names (for the assignee filter). */
export type OperatorListItem = Operator | NamedRef;

export interface OperatorListResponse {
  items: OperatorListItem[];
}

export interface OperatorCreateRequest {
  email: string;
  name: string;
  role: Role;
  password: string;
  max_runtimes?: number;
}

export interface OperatorPatchRequest {
  disabled?: boolean;
  role?: Role;
  max_runtimes?: number;
}

export interface Group {
  id: Uuid;
  name: string;
  profiles: number;
}

export interface GroupListResponse {
  items: Group[];
}

export type GrantTargetKind = "group" | "profile";

export interface GrantFlags {
  can_run: boolean;
  can_view_credentials: boolean;
  can_edit_config: boolean;
  can_export_session: boolean;
}

export interface Grant extends GrantFlags {
  id: Uuid;
  target_kind: GrantTargetKind;
  target_id: Uuid;
  target_name: string | null;
}

export interface GrantListResponse {
  items: Grant[];
}

export interface GrantUpsertRequest extends GrantFlags {
  target_kind: GrantTargetKind;
  target_id: Uuid;
}

// --- audit -------------------------------------------------------------------

export interface AuditItem {
  id: number;
  at: IsoDateTime;
  action: string;
  result: AuditResult;
  target_kind: string | null;
  target_id: Uuid | null;
  profile_id: Uuid | null;
  details: Record<string, JsonValue>;
  actor_kind: ActorKind;
  actor_name: string | null;
  profile_name: string | null;
}

export interface AuditListResponse {
  items: AuditItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface AuditListParams {
  action?: string;
  page?: number;
  page_size?: number;
}

export function isAdminOperator(item: OperatorListItem): item is Operator {
  return "email" in item;
}

// --- vault: accounts bound to a profile --------------------------------------

export type LoginState = "not_logged_in" | "logged_in_by_operator" | "needs_relogin" | "locked_or_restricted";

export const LOGIN_STATES: readonly LoginState[] = ["not_logged_in", "logged_in_by_operator", "needs_relogin", "locked_or_restricted"];

/** Label set by a person (not verified by any system). */
export interface LoginStatus {
  state: LoginState;
  set_by: string | null;
  set_at: IsoDateTime;
}

/** Never contains password / TOTP seed / recovery values: only flags. */
export interface Account {
  id: Uuid;
  profile_id: Uuid;
  platform: string;
  handle: string;
  display_label: string;
  login_id: string;
  has_password: boolean;
  has_totp: boolean;
  has_recovery: boolean;
  credentials_updated_at: IsoDateTime | null;
  created_at: IsoDateTime;
  /** Present in list responses; absent from create/patch responses. */
  login_status?: LoginStatus | null;
}

export interface AccountListResponse {
  items: Account[];
}

/** Write-only secrets: password, totp_seed, recovery. */
export interface AccountCreateRequest {
  platform: string;
  handle: string;
  display_label?: string;
  login_id?: string;
  password?: string;
  totp_seed?: string;
  recovery?: string;
}

/** Omitted = unchanged; "" clears the stored value. */
export interface AccountPatchRequest {
  login_id?: string;
  password?: string;
  totp_seed?: string;
  recovery?: string;
}

/** Plaintext: use immediately (clipboard) and drop. Never store or render. */
export interface RevealedPassword {
  password: string;
  login_id: string;
}

export interface CurrentTotp {
  code: string;
  valid_for_s: number;
}

// --- account security & snapshots (Phase 1) ----------------------------------

export interface OperatorSession {
  id: Uuid;
  created_at: IsoDateTime;
  last_seen_at: IsoDateTime;
  idle_expires_at: IsoDateTime;
  absolute_expires_at: IsoDateTime;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
}

export interface SessionListResponse {
  items: OperatorSession[];
}

export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
}

export interface ChangePasswordResponse {
  ok: boolean;
  revoked_other_sessions: number;
}

export interface MfaResetRequest {
  password: string;
  code: string;
}

export interface ProfileSnapshot {
  rev: number;
  snapshot_id: Uuid;
  kind: string;
  committed_at: IsoDateTime;
  committed_by: string | null;
  format: string;
  engine: EngineId;
  engine_build_id: string;
  size: number | null;
  identity_version: number | null;
  status: string;
  is_head: boolean;
}

export interface ProfileSnapshotListResponse {
  items: ProfileSnapshot[];
}

export interface EmptyTrashResponse {
  purged: number;
  skipped: number;
  results: { id: Uuid; name: string; ok: boolean; code?: string; message?: string }[];
}

// --- storage (S3 / Telegram Cloud) ------------------------------------------

export interface StorageConfig {
  backend: "s3" | "telegram";
  connected: boolean;
  has_api_credentials: boolean;
  telegram_api_id: number | null;
  telegram_user_id: number | null;
  telegram_username: string | null;
  telegram_display_name: string | null;
  telegram_chat_id: string;
  keep_versions: number;
  connected_at: IsoDateTime | null;
  objects: number;
  total_bytes: number;
}

export interface TelegramQrStartResponse {
  login_id: string;
  status: string;
  qr_url: string;
}

export interface TelegramQrPollResponse {
  login_id: string;
  status: "waiting_scan" | "password_required" | "connected" | "expired" | "error";
  qr_url: string | null;
  error: string | null;
  user: { id: number; username: string | null; display_name: string } | null;
}
