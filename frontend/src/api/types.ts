// Mirrors backend/app/schemas.py and backend/app/models.py enums.

export type UserRole = "user" | "instructor" | "admin";

export interface User {
  id: number;
  username: string;
  email: string;
  role: UserRole;
  // Lives on the profile row, not the user row, and is null for
  // accounts created before it became required at registration.
  full_name: string | null;
  // Set only for an account created via api.loginAsGuest() - drives the
  // Lab-mode restriction on DashboardPage.tsx. The real boundary is
  // server-side (routers/reservations.py); this only lets the UI grey
  // the button out instead of a guest discovering the 403 by clicking it.
  is_guest: boolean;
}

export interface CaptchaResponse {
  success: boolean;
  background_image: string;
  piece_image: string;
  canvas_width: number;
  canvas_height: number;
  piece_width: number;
  piece_height: number;
  piece_top: number;
}

export interface MessageResponse {
  success: boolean;
  message: string;
}

export interface LoginResult {
  success: boolean;
  require_2fa: boolean;
  message?: string;
}

export type LabStatus = "available" | "occupied";

/** Whether a board is usable by anyone logged in, or only by the courses
 *  that were granted it. See backend services/lab_access.py. */
export type LabAccessPolicy = "open" | "groups";

export interface Lab {
  id: number;
  name: string;
  description: string | null;
  status: LabStatus;
  queue_count: number;
  image_url: string | null;
  keywords: string[] | null;
  features: string[] | null;
  is_public: boolean;
  next_available_at: string | null;
  guide_url: string | null;
  // null means this lab has no per-lab override and is still using the
  // global default (Fleet page's per-lab duration editor sets these).
  demo_session_duration_seconds: number | null;
  lab_session_duration_seconds: number | null;
  // "open" unless an admin has restricted this board to enrolled courses.
  // Students only ever receive labs they may use, so this is really only
  // of interest to the admin views.
  access_policy: LabAccessPolicy;
  // null for a lab with no deployment, which is every lab until an
  // admin binds one.
  deployment_status: string | null;
  unavailable_reason: string | null;
}

export interface LabAccess {
  backend_url: string;
}

export type ReservationStatus = "pending" | "active" | "completed" | "cancelled" | "expired";

// The two experiences the same physical board can be served in: "demo"
// (button-driven, pre-built bitstreams) vs "lab" (upload and program your
// own .sof/.bit). Mirrors backend ReservationAccessType.
export type AccessType = "demo" | "lab";

export interface Reservation {
  id: number;
  lab_id: number;
  lab_name: string;
  reservation_date: string | null;
  reservation_time: string | null;
  status: ReservationStatus;
  access_type: AccessType;
  queue_position: number;
  created_at: string;
  usage_start_time: string | null;
  session_ends_at: string | null;
  access_deadline: string | null;
}

export interface Profile {
  full_name: string | null;
  school: string | null;
  department: string | null;
  date_of_birth: string | null;
  bio: string | null;
  social_links: Record<string, string> | null;
  is_public: boolean;
  hidden_fields: string[] | null;
}

export interface PublicProfile {
  username: string;
  is_public: boolean;
  full_name: string | null;
  school: string | null;
  department: string | null;
  date_of_birth: string | null;
  bio: string | null;
  social_links: Record<string, string> | null;
}

export interface LabUsageStat {
  lab_id: number;
  lab_name: string;
  image_url: string | null;
  session_count: number;
}

export interface MyStats {
  labs_demoed: LabUsageStat[];
  labs_completed: LabUsageStat[];
  total_reservations: number;
  completed_count: number;
  cancelled_count: number;
  expired_count: number;
  upcoming_count: number;
  login_times: string[];
}

export interface CalendarEntry {
  lab_id: number;
  lab_name: string;
  username: string;
  status: ReservationStatus;
  start_time: string;
  end_time: string;
}

export interface AdminUserSummary {
  id: number;
  username: string;
  email: string;
  role: UserRole;
  created_at: string;
  is_root_admin: boolean;
  completed_labs: number;
  completed_sessions: number;
  total_reservations: number;
  has_profile: boolean;
}

export interface AdminReservation {
  id: number;
  lab_id: number;
  lab_name: string;
  status: ReservationStatus;
  reservation_date: string | null;
  reservation_time: string | null;
  created_at: string;
  usage_start_time: string | null;
  usage_end_time: string | null;
}

export interface AdminUserDetail {
  id: number;
  username: string;
  email: string;
  role: UserRole;
  created_at: string;
  is_root_admin: boolean;
  profile: Profile | null;
  reservations: AdminReservation[];
}

export interface AdminEntry {
  email: string;
  is_root_admin: boolean;
  is_registered: boolean;
  user_id: number | null;
  username: string | null;
  granted_at: string | null;
}

// --- fleet inventory ---
//
// Mirrors the backend's schemas for the shuttle/board/template model.
// A "shuttle" is one machine with hardware attached; a "board" is the
// human-registered meaning of a programmer's serial number; a "template"
// is what a lab requires, and a "deployment" binds a catalogue entry to
// a real board.

export interface ShuttleRepoStatus {
  name: string;
  current_commit: string | null;
  remote_commit: string | null;
  commits_behind: number | null;
  error: string | null;
  checked_at: string;
  // None when nothing is queued or in flight for this repo right now.
  update_status: string | null;
  // Tail of what the last update printed on the shuttle, and when it
  // stopped - what the Fleet page's update log dialog shows.
  update_output: string | null;
  update_finished_at: string | null;
}

/** One rung of the diagnostic ladder.
 *
 * `ok` is a tri-state and must be rendered as one: true passed, false
 * failed, null NOT APPLICABLE. Colouring a null red would report a
 * check that was deliberately skipped as a fault. */
export interface Probe {
  key: string;
  label: string;
  target: string;
  ok: boolean | null;
  detail: string;
  ms: number | null;
}

/** Why a shuttle is not reporting, measured rather than assumed.
 *
 * `headline` and `hint` are admin-only: they name internal addresses,
 * ports and container names. The student-facing wording never comes
 * from here - it arrives already sanitised as a deployment's `reason`. */
export interface ShuttleDiagnosis {
  // "healthy" | "unreachable" | "ip_unresponsive" | "host_unresponsive"
  // | "agent_container_down" | "lab_service_down" | "lab_service_partial"
  // | "agent_down" | "no_address"
  code: string;
  headline: string;
  hint: string | null;
  probes: Probe[];
  checked_at: string;
}

export interface Shuttle {
  id: number;
  name: string;
  // Self-reported by the agent - diagnostic only.
  hostname: string | null;
  // Admin-set. The only field that decides where student traffic goes.
  address: string | null;
  role: string;
  agent_version: string | null;
  last_report_at: string | null;
  // Observed from the connection the last report arrived on - where the
  // AGENT lives, which is usually a different container from `address`.
  last_report_ip: string | null;
  created_at: string;
  // Derived per request, never stored - "online" | "offline" | "never_reported".
  status: string;
  device_count: number;
  repos: ShuttleRepoStatus[];
  // Only present for a shuttle that is not online, and only once a probe
  // has actually completed - the list endpoint never blocks waiting for
  // one, so the first poll after a failure can still be null.
  diagnosis: ShuttleDiagnosis | null;
}

export interface ShuttleEnrolled {
  success: boolean;
  shuttle: Shuttle;
  // Shown exactly once; only its hash is stored server-side.
  token: string;
  message: string;
}

export interface Device {
  id: number;
  shuttle_id: number;
  kind: string;
  usb_vendor_id: string;
  usb_product_id: string;
  usb_serial: string | null;
  product: string | null;
  manufacturer: string | null;
  sysfs_path: string;
  signature: string | null;
  jtag_chain: { idcode: string; name: string | null; kind: string | null }[] | null;
  // null = could not determine, deliberately distinct from false.
  has_video_signal: boolean | null;
  is_present: boolean;
  first_seen_at: string;
  last_seen_at: string;
}

export interface UnclaimedDevice {
  device_id: number;
  shuttle_id: number;
  shuttle_name: string;
  usb_serial: string;
  product: string | null;
  manufacturer: string | null;
  signature: string | null;
  sysfs_path: string;
  jtag_chain: { idcode: string; name: string | null; kind: string | null }[] | null;
  first_seen_at: string;
}

export interface Board {
  id: number;
  label: string;
  family: string;
  expected_idcode: string | null;
  programmer_serial: string;
  video_capture_serial: string | null;
  gpio_endpoint: string | null;
  notes: string | null;
  created_at: string;
  // Set only to resolve a serial collision (two physical programmers
  // reporting the same, non-unique clone serial) - null for the
  // ordinary case where the serial alone is trusted.
  pinned_shuttle_id: number | null;
  pinned_sysfs_path: string | null;
  // Resolved live: a board is wherever its programmer is reported from
  // (or, once pinned, wherever the pin says - see backend _board_out).
  shuttle_id: number | null;
  shuttle_name: string | null;
}

/** One live device behind a serial collision. */
export interface DeviceOccurrence {
  device_id: number;
  shuttle_id: number;
  shuttle_name: string;
  shuttle_address: string | null;
  sysfs_path: string;
  product: string | null;
  manufacturer: string | null;
  first_seen_at: string;
  usb_vendor_id: string;
  usb_product_id: string;
  // Whether this chip is a known-safe EEPROM rewrite target - see the
  // backend's services/rebrand.py. False for anything not explicitly
  // verified (e.g. Magewell capture cards - different silicon, no known
  // rewrite path).
  rebrandable: boolean;
  rebrand_block_reason: string | null;
}

/** The same USB identity reported live by more than one device at once -
 *  almost always a non-unique factory serial on a cheap clone, not a
 *  software bug. Resolved by unplugging all-but-one and pinning each as
 *  it's identified by elimination. */
export interface SerialCollision {
  kind: string;
  usb_serial: string;
  occurrences: DeviceOccurrence[];
}

/** Mirrors the backend's discriminated union in
 *  services/requirements.py. Adding a requirement type means adding a
 *  member here and a matching subclass there - the two lists are the
 *  same contract seen from either end, so a mismatch shows up as a type
 *  error rather than a runtime surprise. */
export type LabRequirement =
  | { type: "fpga"; family: string }
  | { type: "programmer"; signature: string }
  | { type: "video_capture"; require_signal: boolean }
  | { type: "gpio" };

export interface LabTemplate {
  id: number;
  name: string;
  description: string | null;
  requirements: LabRequirement[];
  created_at: string;
}

export interface RequirementResult {
  type: string;
  // "satisfied" | "missing" | "degraded" - three states, because
  // "buy one" and "check the cable" are different instructions.
  status: string;
  message: string;
}

export interface GapReport {
  shuttle_id: number;
  shuttle_name: string;
  template_id: number;
  template_name: string;
  deployable: boolean;
  missing_count: number;
  results: RequirementResult[];
  // Which board the per-board results (video_capture, gpio) were
  // checked against - null if the template names no family, or if it
  // names one this shuttle has no board of yet (the "fpga: missing"
  // case - nothing existing to fix a field on, only a new board to
  // register).
  board_id: number | null;
  family: string | null;
}

export interface Deployment {
  id: number;
  lab_id: number;
  lab_name: string;
  template_id: number;
  template_name: string;
  board_id: number;
  board_label: string;
  port: number;
  is_enabled: boolean;
  created_at: string;
  shuttle_id: number | null;
  shuttle_name: string | null;
  backend_url: string | null;
  available: boolean;
  reason: string | null;
  last_access_error: string | null;
  last_access_error_at: string | null;
}

export interface DiscoveredHost {
  ip: string;
  mac: string | null;
  vendor: string;
  // "raspberry_pi" | "proxmox" | "host"
  kind: string;
  open_ports: number[];
  note: string | null;
}

export interface ScanResult {
  subnet: string;
  duration_ms: number;
  hosts: DiscoveredHost[];
}

export interface ProvisionRequest {
  ssh_user: string;
  ssh_password: string;
  ssh_host?: string | null;
  boards: string[];
  device_map: Record<string, string>;
  board_uart: Record<string, { host: string; port: number }>;
  quartus_installer_path?: string;
  // "dhcp" needs nothing else; "manual" requires lab_ip and agent_ip -
  // this fleet's own lab VLAN has no DHCP server at all to fall back to.
  network_mode?: "dhcp" | "manual";
  lab_ip?: string;
  agent_ip?: string;
  network_gateway?: string;
  // Independent of network_mode - a network can have working DHCP and
  // still refuse public DNS lookups (confirmed here: 8.8.8.8/1.1.1.1/
  // 9.9.9.9 all blocked on port 53).
  dns_nameservers?: string;
  // The lab container's HTTP credential (wsgi_app_patched.py) - required,
  // no default, must match what the portal is configured to send.
  weblab_password: string;
}

export interface ProvisionJobStarted {
  success: boolean;
  job_id: string;
  shuttle_id: number;
  status: string;
}

export interface ProvisionJobStatus {
  job_id: string;
  shuttle_id: number;
  // "pending" | "running" | "succeeded" | "failed"
  status: string;
  returncode: number | null;
  started_at: string | null;
  finished_at: string | null;
  log: string[];
}

export interface InstallerUploaded {
  path: string;
}

export interface SshCredentials {
  ssh_user: string;
  ssh_password: string;
  ssh_host?: string | null;
}

/** One lab container docker actually has running on a shuttle, and the
 *  port it published - what a Deployment's port field should be copied
 *  from instead of typed by hand. */
export interface DockerPort {
  container: string;
  family: string;
  port: number | null;
}

export interface SshCheckResult {
  ok: boolean;
  message: string;
}

export interface DetectedDevice {
  present: boolean;
  path: string;
  info: string;
}

export interface DetectedDevices {
  pve: string;
  usb_blaster: DetectedDevice;
  capture: DetectedDevice;
  videos: string[];
  serial: string[];
}

export interface HwDevice {
  id: string;
  path: string;
  label: string;
}

export interface HardwareScan {
  kind: string;
  devices: HwDevice[];
}

export interface PiProvisionRequest {
  pi_host: string;
  ssh_user: string;
  ssh_password: string;
  board: string;
}

export interface PiProvisionJobStarted {
  success: boolean;
  job_id: string;
  pi_host: string;
  status: string;
}

export class ApiError extends Error {
  status: number;
  // Set from the response's Retry-After header when present (e.g. the
  // registration and resend-2fa rate limits) so callers can drive a live
  // countdown instead of just showing the static message once.
  retryAfterSeconds?: number;

  constructor(status: number, message: string, retryAfterSeconds?: number) {
    super(message);
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

// --- groups, invitations, quotas ---

export interface Group {
  id: number;
  name: string;
  description: string | null;
  parent_id: number | null;
  created_at: string;
  member_count: number;
  instructor_count: number;
  total_member_count: number;
  // How deep in the tree this group sits. The list arrives parent-first,
  // so rendering it in order with an indent of `depth` reproduces the
  // hierarchy without any client-side tree building.
  depth: number;
  // Whether this group is listed for students to ask to join.
  is_open_for_requests: boolean;
  // Only non-zero for someone allowed to review them.
  pending_request_count: number;
}

/** One entry of the experiment catalogue. Code-defined on the backend
 *  (services/experiments.py) because each entry is bound to specific
 *  hardware actions and to button ids in the pages CT300 serves. */
export interface Experiment {
  key: string;
  name: string;
  description: string;
  boards: string;
}

/** What a group - or one person - may run. Presented as a checklist of
 *  what is enabled, though it is stored as restrictions. */
export interface ExperimentAccess {
  experiment: Experiment;
  enabled: boolean;
  reason: string | null;
  // Set when the block comes from a parent group (or, for a user, from
  // one of their groups) rather than from the subject itself - the UI
  // must not offer a toggle here that would appear to do nothing.
  inherited_from_group_id: number | null;
  inherited_from_group_name: string | null;
}

export type JoinRequestStatus = "pending" | "approved" | "rejected";

/** A group as an applicant sees it - name, description, and where their
 *  own application stands. No membership details: this list is readable
 *  by every account. */
export interface JoinableGroup {
  id: number;
  name: string;
  description: string | null;
  is_member: boolean;
  request_status: JoinRequestStatus | null;
  request_id: number | null;
  // Only carried back on a refusal.
  decision_note: string | null;
}

/** One application, as its reviewer sees it. */
export interface JoinRequest {
  id: number;
  group_id: number;
  group_name: string;
  user_id: number;
  username: string;
  email: string;
  status: JoinRequestStatus;
  message: string | null;
  created_at: string;
  decided_at: string | null;
  decided_by_username: string | null;
  decision_note: string | null;
}

export interface GroupMember {
  user_id: number;
  username: string;
  email: string;
  role: UserRole;
}

export interface Quota {
  id: number;
  group_id: number;
  group_name: string;
  lab_id: number;
  lab_name: string;
  time_allowed_seconds: number;
  priority: number;
  initialization_in_accounting: boolean;
  // Suspends the row without discarding the numbers next to it. On a
  // course-restricted board this is also what lets the group in at all.
  enabled: boolean;
  // The policy of the lab this row points at, so the UI can say whether
  // the row is a quota only or a quota plus an access grant.
  lab_access_policy: LabAccessPolicy;
}

export interface GroupDetail extends Group {
  members: GroupMember[];
  instructors: GroupMember[];
  quotas: Quota[];
}

export interface AddMembersResult {
  added: string[];
  already_members: string[];
  unknown: string[];
}

export interface Invitation {
  id: number;
  token: string;
  url: string;
  group_id: number;
  group_name: string;
  created_at: string;
  expires_at: string | null;
  max_uses: number | null;
  uses_count: number;
  allow_register: boolean;
  is_active: boolean;
  is_usable: boolean;
}

export interface InvitationRedemption {
  user_id: number;
  username: string;
  email: string;
  redeemed_at: string;
}

export interface InvitationInfo {
  valid: boolean;
  reason: string | null;
  group_name: string | null;
  allow_register: boolean;
  expires_at: string | null;
  remaining_uses: number | null;
}

// --- usage log ---

export interface UsageRow {
  reservation_id: number;
  user_id: number;
  username: string;
  email: string;
  lab_id: number;
  lab_name: string;
  status: string;
  access_type: AccessType;
  created_at: string;
  usage_start_time: string | null;
  usage_end_time: string | null;
  origin_ip: string | null;
  duration_seconds: number | null;
  bitstream_count: number;
  // 0 of 0 means this board has no criteria configured for that mode, so
  // the log shows a dash rather than a score.
  objectives_total: number;
  objectives_done: number;
  objectives_complete: boolean;
}

export interface UsagePage {
  total: number;
  limit: number;
  offset: number;
  rows: UsageRow[];
}

export interface UsageDetail extends UsageRow {
  user_agent: string | null;
  reservation_date: string | null;
  reservation_time: string | null;
  hardware_started_at: string | null;
  weblab_session_started: boolean;
  groups: string[];
  bitstreams: Bitstream[];
  objectives: ObjectiveProgress[];
  events: ReservationEvent[];
}

// --- lab completion criteria ---

export type ObjectiveMetric =
  | "inference_completed"
  | "inference_custom_drawing"
  | "drawing_created"
  | "bitstream_programmed_ok"
  | "experiment_programmed"
  | "images_visited";

export interface LabObjective {
  id: number;
  lab_id: number;
  access_type: AccessType;
  key: string;
  label: string;
  metric: ObjectiveMetric;
  target: number;
  order_index: number;
  is_required: boolean;
  enabled: boolean;
}

export interface ObjectiveMetricInfo {
  metric: ObjectiveMetric;
  label: string;
  description: string;
  applies_to: string;
}

export interface ObjectiveProgress {
  key: string;
  label: string;
  metric: ObjectiveMetric;
  target: number;
  current: number;
  is_required: boolean;
  done: boolean;
}

export interface ReservationEvent {
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
}

// --- dashboard ---

export interface UsagePoint {
  date: string;
  count: number;
}

export interface LabSeries {
  lab_id: number;
  lab_name: string;
  points: UsagePoint[];
}

export interface HeatmapCell {
  weekday: number;
  hour: number;
  count: number;
}

export interface DurationBucket {
  lower_seconds: number;
  upper_seconds: number;
  count: number;
}

export interface LabUsageCount {
  lab_id: number;
  lab_name: string;
  count: number;
}

export interface TopUser {
  user_id: number;
  username: string;
  session_count: number;
  total_seconds: number;
}

export interface GeoCount {
  // ISO 3166-1 alpha-2, or "LOCAL" for sessions driven from inside the
  // lab's own networks - those have no country and are reported beside
  // the map rather than on it.
  country_code: string;
  count: number;
}

export interface AdminOverview {
  total_users: number;
  total_sessions: number;
  sessions_last_7_days: number;
  active_now: number;
  total_seconds_used: number;
  daily_total: UsagePoint[];
  daily_by_lab: LabSeries[];
  heatmap: HeatmapCell[];
  duration_histogram: DurationBucket[];
  per_lab: LabUsageCount[];
  top_users: TopUser[];
  latest_uses: UsageRow[];
  geo: GeoCount[];
  geo_unlocated: number;
  geo_available: boolean;
}

// --- bitstream archive ---

export interface Bitstream {
  id: number;
  reservation_id: number;
  user_id: number;
  username: string;
  lab_id: number;
  lab_name: string;
  filename: string;
  sha256: string;
  size_bytes: number;
  programmed_ok: boolean | null;
  uploaded_at: string;
  has_file: boolean;
}

export interface BitstreamPage {
  total: number;
  limit: number;
  offset: number;
  rows: Bitstream[];
}

export interface CopyUpload {
  user_id: number;
  username: string;
  uploaded_at: string;
}

export interface CopyCluster {
  sha256: string;
  filename: string;
  size_bytes: number;
  lab_id: number;
  lab_name: string;
  uploads: CopyUpload[];
}

export interface CopyGraphNode {
  user_id: number;
  username: string;
  out_degree: number;
  in_degree: number;
}

export interface CopyGraphEdge {
  source_user_id: number;
  target_user_id: number;
  weight: number;
}

export interface PlagiarismReport {
  clusters: CopyCluster[];
  nodes: CopyGraphNode[];
  edges: CopyGraphEdge[];
}

export interface Announcement {
  id: number;
  title: string;
  body: string;
  is_active: boolean;
  created_at: string;
  has_image: boolean;
}

/** One image dropped into an announcement body while it was being written.
 *  Not tied to an announcement row - `url` is what goes into the markdown. */
export interface AnnouncementMedia {
  filename: string;
  url: string;
}

export type SmtpMode = "ssl" | "starttls" | "plain";

/** Effective SMTP config (DB override merged with the .env bootstrap
 *  default) shown in Admin -> Settings. smtp_password is never sent back -
 *  has_password is the only thing the UI can know about it. */
export interface EmailSettings {
  email_enabled: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_mode: SmtpMode;
  smtp_username: string;
  has_password: boolean;
  mail_from_email: string;
  mail_from_name: string;
  is_customized: boolean;
}

/** A PUT only changes the fields present here - see EmailSettingsUpdate in
 *  backend/app/schemas.py for the omitted/null/"" distinction. */
export interface EmailSettingsUpdate {
  email_enabled?: boolean;
  smtp_host?: string;
  smtp_port?: number;
  smtp_mode?: SmtpMode;
  smtp_username?: string;
  smtp_password?: string;
  mail_from_email?: string;
  mail_from_name?: string;
}
