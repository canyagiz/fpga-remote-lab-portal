import {
  AdminEntry,
  Announcement,
  AnnouncementMedia,
  Board,
  Deployment,
  Device,
  GapReport,
  DetectedDevices,
  DockerPort,
  HardwareScan,
  InstallerUploaded,
  PiProvisionJobStarted,
  PiProvisionRequest,
  SshCheckResult,
  SshCredentials,
  LabRequirement,
  LabTemplate,
  ScanResult,
  ProvisionJobStarted,
  ProvisionJobStatus,
  ProvisionRequest,
  Shuttle,
  ShuttleDiagnosis,
  ShuttleEnrolled,
  ShuttleRepoStatus,
  UnclaimedDevice,
  AccessType,
  AddMembersResult,
  AdminOverview,
  AdminUserDetail,
  AdminUserSummary,
  ApiError,
  BitstreamPage,
  EmailSettings,
  EmailSettingsUpdate,
  Group,
  GroupDetail,
  GroupMember,
  Invitation,
  InvitationInfo,
  LabObjective,
  ObjectiveMetric,
  ObjectiveMetricInfo,
  InvitationRedemption,
  PlagiarismReport,
  Quota,
  UsageDetail,
  UsagePage,
  CalendarEntry,
  CaptchaResponse,
  Experiment,
  ExperimentAccess,
  JoinableGroup,
  JoinRequest,
  JoinRequestStatus,
  Lab,
  LabAccess,
  LabAccessPolicy,
  LoginResult,
  MessageResponse,
  MyStats,
  Profile,
  PublicProfile,
  Reservation,
  SerialCollision,
  User,
} from "./types";

// Never let an error surface as an empty toast. `response.statusText` is
// the obvious fallback and it is always "" in the browser on this site:
// HTTP/2 dropped the reason phrase from the status line entirely, and the
// edge nginx serves h2. So anything that isn't our own {detail: ...} JSON
// - an nginx 502/504 HTML page, most of all - used to produce an ApiError
// with a blank message and a red bubble with nothing written in it. The
// 504 case is the one that actually bit: registration held the request
// open while it tried to reach an unreachable SMTP host, nginx gave up at
// 60s, and the person was told nothing at all.
function statusFallbackMessage(status: number): string {
  if (status === 0) return "Couldn't reach the server — is the connection up?";
  if (status === 502 || status === 503) return "The server is unavailable right now. Please try again in a moment.";
  if (status === 504) {
    return "The server took too long to answer. Your request may still have gone through — check before retrying.";
  }
  if (status === 413) return "That upload is larger than the server accepts.";
  return `Unexpected server error (HTTP ${status}).`;
}

// FastAPI's own validation errors (422) send `detail` as an ARRAY of
// {loc, msg, type} objects, not a string - passing that straight to
// ApiError's Error-subclass constructor stringified the array as the
// unhelpful "[object Object]" seen in toasts (e.g. the email
// deliverability check's message never actually reached the user).
// A plain string detail (every other error in this app) passes through
// unchanged.
function extractErrorMessage(detail: unknown, fallback: string): string {
  // A blank string counts as no detail at all - it would put us right back
  // to the empty toast this whole path exists to prevent.
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const messages = detail.map((e) => {
      const msg = e && typeof e === "object" && "msg" in e ? String(e.msg) : String(e);
      // Pydantic prefixes every raised ValueError with this - it's
      // meaningless to a user reading the toast.
      return msg.replace(/^Value error, /, "");
    });
    if (messages.length) return messages.join(" ");
  }
  return fallback;
}

// AuthContext registers a handler here (it can't be called directly from
// this plain module - it needs React state/router access to log the user
// out and navigate). Lets a 401 on ANY request - not just the ones a
// screen already has an error handler wired up for - be recognized as
// "this session just got invalidated" (e.g. logging in elsewhere killed
// it) instead of surfacing as a raw, repeated "Not authenticated" toast
// from whatever background poll happened to hit it first.
let onUnauthorized: ((detail: string) => void) | null = null;
export function setUnauthorizedHandler(handler: ((detail: string) => void) | null) {
  onUnauthorized = handler;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...options,
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
    },
  });

  if (!response.ok) {
    let detail: string = response.statusText || statusFallbackMessage(response.status);
    try {
      const body = await response.json();
      detail = extractErrorMessage(body.detail, detail);
    } catch {
      // Response body wasn't JSON - fall back to the status text above.
    }
    if (response.status === 401) onUnauthorized?.(detail);
    const retryAfter = response.headers.get("Retry-After");
    throw new ApiError(response.status, detail, retryAfter ? Number(retryAfter) : undefined);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return response.json() as Promise<T>;
}

// Same error handling as request() above, minus the forced JSON
// Content-Type header - the browser sets its own multipart boundary for
// a FormData body, and overriding it here would break the upload.
async function postForm<T>(path: string, form: FormData): Promise<T> {
  const response = await fetch(path, { method: "POST", credentials: "same-origin", body: form });
  if (!response.ok) {
    let detail: string = response.statusText || statusFallbackMessage(response.status);
    try {
      const body = await response.json();
      detail = extractErrorMessage(body.detail, detail);
    } catch {
      // Response body wasn't JSON - fall back to the status text above.
    }
    if (response.status === 401) onUnauthorized?.(detail);
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

const get = <T>(path: string) => request<T>(path);
const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body !== undefined ? JSON.stringify(body) : undefined });
const put = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "PUT", body: body !== undefined ? JSON.stringify(body) : undefined });
const del = <T>(path: string) => request<T>(path, { method: "DELETE" });

// --- auth ---

export const getCsrfToken = () => get<{ success: boolean; token: string }>("/api/auth/csrf-token");
export const getCaptcha = () => get<CaptchaResponse>("/api/auth/captcha");

export const register = (data: {
  username: string;
  email: string;
  password: string;
  full_name: string;
  captcha_answer: number;
  csrf_token: string;
  website?: string;
  // Set when the visitor arrived through an invitation link. A stale
  // token does not fail the registration - the account is created either
  // way, it simply joins no group.
  invitation_token?: string | null;
}) => post<LoginResult>("/api/auth/register", { website: "", ...data });

export const login = (username: string, password: string) =>
  post<LoginResult>("/api/auth/login", { username, password });

// No credentials, no captcha, no CSRF token - one click from the landing
// page and the caller is signed in as a throwaway guest (see
// routers/auth.py::start_guest_session for why that's safe).
export const loginAsGuest = () => post<LoginResult>("/api/auth/guest");

export const verify2FA = (code: string) => post<User>("/api/auth/verify-2fa", { code });
export const resend2FA = () => post<MessageResponse>("/api/auth/resend-2fa");
export const logout = () => post<MessageResponse>("/api/auth/logout");
export const getMe = () => get<User>("/api/auth/me");

// --- labs ---

export const getLabs = () => get<Lab[]>("/api/labs");
export const publishLab = (labId: number, is_public: boolean) =>
  request<Lab>(`/api/labs/${labId}/publish`, { method: "PATCH", body: JSON.stringify({ is_public }) });
export const updateLabDurations = (
  labId: number,
  demoSeconds: number,
  labSeconds: number,
) =>
  request<Lab>(`/api/labs/${labId}/durations`, {
    method: "PATCH",
    body: JSON.stringify({
      demo_session_duration_seconds: demoSeconds,
      lab_session_duration_seconds: labSeconds,
    }),
  });
export const updateLabAccessPolicy = (labId: number, access_policy: LabAccessPolicy) =>
  request<Lab>(`/api/labs/${labId}/access-policy`, {
    method: "PATCH",
    body: JSON.stringify({ access_policy }),
  });
export const accessLab = (id: number, view?: string) =>
  get<LabAccess>(`/api/labs/${id}/access${view ? `?view=${encodeURIComponent(view)}` : ""}`);

// --- reservations ---

export const getMyReservations = () => get<Reservation[]>("/api/reservations/mine");

export const makeReservation = (
  labId: number,
  date: string,
  time: string,
  accessType: AccessType,
  view?: string,
) =>
  post<Reservation>("/api/reservations", {
    lab_id: labId,
    reservation_date: date,
    reservation_time: time,
    access_type: accessType,
    view,
  });

export const accessNow = (labId: number, accessType: AccessType, view?: string) =>
  post<Reservation>("/api/reservations/access-now", { lab_id: labId, access_type: accessType, view });
export const cancelReservation = (id: number) => post<Reservation>(`/api/reservations/${id}/cancel`);
export const completeLabUsage = (id: number) => post<Reservation>(`/api/reservations/${id}/complete`);
export const getCalendar = () => get<CalendarEntry[]>("/api/reservations/calendar");

// --- stats ---

export const getMyStats = () => get<MyStats>("/api/stats/me");

// --- profile ---

export const getMyProfile = () => get<Profile>("/api/profile");
export const updateMyProfile = (data: Profile) => put<Profile>("/api/profile", data);
export const deleteMyAccount = (password: string) =>
  request<MessageResponse>("/api/profile", {
    method: "DELETE",
    body: JSON.stringify({ password }),
  });
export const getUserProfile = (username: string) =>
  get<PublicProfile>(`/api/profile/${encodeURIComponent(username)}`);

// --- admin panel ---

export const getAdminUsers = () => get<AdminUserSummary[]>("/api/admin/users");
export const getAdminUserDetail = (id: number) => get<AdminUserDetail>(`/api/admin/users/${id}`);
export const deleteAdminUser = (id: number, force = false) =>
  del<MessageResponse>(`/api/admin/users/${id}${force ? "?force=true" : ""}`);
export const getAdmins = () => get<AdminEntry[]>("/api/admin/admins");
export const grantAdmin = (email: string) => post<MessageResponse>("/api/admin/admins", { email });
export const revokeAdmin = (email: string) =>
  del<MessageResponse>(`/api/admin/admins/${encodeURIComponent(email)}`);

// --- admin: email verification / SMTP settings ---

export const getEmailSettings = () => get<EmailSettings>("/api/admin/settings/email");
export const updateEmailSettings = (data: EmailSettingsUpdate) =>
  put<EmailSettings>("/api/admin/settings/email", data);
export const sendTestEmail = () => post<MessageResponse>("/api/admin/settings/email/test");

// --- fleet inventory (admin) ---

export const getShuttles = () => get<Shuttle[]>("/api/admin/fleet/shuttles");
// The response carries the agent token in plaintext - it is the only
// time the server will ever produce it, so the caller must show it to
// the admin rather than discard it.
export const enrolShuttle = (name: string, address: string, role = "worker") =>
  post<ShuttleEnrolled>("/api/admin/fleet/shuttles", { name, address, role });
export const rotateShuttleToken = (id: number) =>
  post<ShuttleEnrolled>(`/api/admin/fleet/shuttles/${id}/rotate-token`);
export const setShuttleAddress = (id: number, address: string) =>
  put<Shuttle>(`/api/admin/fleet/shuttles/${id}/address`, { address });
export const renameShuttle = (id: number, name: string) =>
  put<Shuttle>(`/api/admin/fleet/shuttles/${id}/name`, { name });
// POST, not GET: this puts packets on the network every time it is
// called rather than reading stored state, and it deliberately bypasses
// the server's short-lived cache. Expect it to take a couple of seconds
// when the shuttle is genuinely unreachable - that is the timeouts
// being waited out, which is the measurement.
export const diagnoseShuttle = (id: number) =>
  post<ShuttleDiagnosis>(`/api/admin/fleet/shuttles/${id}/diagnose`);
export const deleteShuttle = (id: number) =>
  del<MessageResponse>(`/api/admin/fleet/shuttles/${id}`);
export const triggerRepoUpdate = (shuttleId: number, repoName: string) =>
  post<ShuttleRepoStatus>(`/api/admin/fleet/shuttles/${shuttleId}/repos/${repoName}/update`);

export const getFleetDevices = (opts: { includeAbsent?: boolean; shuttleId?: number } = {}) => {
  const params = new URLSearchParams();
  if (opts.includeAbsent) params.set("include_absent", "true");
  if (opts.shuttleId !== undefined) params.set("shuttle_id", String(opts.shuttleId));
  const qs = params.toString();
  return get<Device[]>(`/api/admin/fleet/devices${qs ? `?${qs}` : ""}`);
};
export const getUnclaimedDevices = () =>
  get<UnclaimedDevice[]>("/api/admin/fleet/boards/unclaimed");

// Every device currently reporting one USB identity - what the collision
// ceremony polls before and after asking someone to unplug one physical
// unit, so the row that disappears identifies which shuttle it was on.
export const getDevicesBySerial = (kind: string, usbSerial: string, includeAbsent = false) => {
  const params = new URLSearchParams({ kind, usb_serial: usbSerial });
  if (includeAbsent) params.set("include_absent", "true");
  return get<Device[]>(`/api/admin/fleet/devices/by-serial?${params.toString()}`);
};

export const getCollisions = () => get<SerialCollision[]>("/api/admin/fleet/collisions");

// Records a human's resolution of a serial collision: this board is
// physically on this shuttle (and, if needed, this port).
export const pinBoard = (id: number, data: { shuttle_id: number; sysfs_path?: string | null }) =>
  post<Board>(`/api/admin/fleet/boards/${id}/pin`, data);

export const getBoards = () => get<Board[]>("/api/admin/fleet/boards");
export const registerBoard = (data: {
  label: string;
  family: string;
  programmer_serial: string;
  expected_idcode?: string | null;
  video_capture_serial?: string | null;
  gpio_endpoint?: string | null;
  notes?: string | null;
  pinned_shuttle_id?: number | null;
  pinned_sysfs_path?: string | null;
}) => post<Board>("/api/admin/fleet/boards", data);
// Partial: only the fields sent are touched, so this cannot blank the
// rest. An empty string clears an optional field.
export const updateBoard = (
  id: number,
  data: Partial<{
    label: string;
    family: string;
    expected_idcode: string | null;
    video_capture_serial: string | null;
    gpio_endpoint: string | null;
    notes: string | null;
  }>,
) => request<Board>(`/api/admin/fleet/boards/${id}`, { method: "PATCH", body: JSON.stringify(data) });
export const deleteBoard = (id: number) => del<MessageResponse>(`/api/admin/fleet/boards/${id}`);

export const getTemplates = () => get<LabTemplate[]>("/api/admin/fleet/templates");
export const createTemplate = (data: {
  name: string;
  description?: string | null;
  requirements: LabRequirement[];
}) => post<LabTemplate>("/api/admin/fleet/templates", data);
export const deleteTemplate = (id: number) =>
  del<MessageResponse>(`/api/admin/fleet/templates/${id}`);

export const getGaps = () => get<GapReport[]>("/api/admin/fleet/gaps");
export const getTemplateGaps = (id: number) =>
  get<GapReport[]>(`/api/admin/fleet/templates/${id}/gaps`);
export const getUnusedDevices = () => get<Device[]>("/api/admin/fleet/unused");

// A read-only TCP-connect sweep of the portal's own subnet, admin-only.
export const scanNetwork = () => post<ScanResult>("/api/admin/fleet/scan");

export const getDeployments = () => get<Deployment[]>("/api/admin/fleet/deployments");
export const createDeployment = (data: {
  lab_id: number;
  template_id: number;
  board_id: number;
  port: number;
}) => post<Deployment>("/api/admin/fleet/deployments", data);
export const setDeploymentEnabled = (id: number, enabled: boolean) =>
  post<Deployment>(`/api/admin/fleet/deployments/${id}/enable?enabled=${enabled}`);
export const deleteDeployment = (id: number) =>
  del<MessageResponse>(`/api/admin/fleet/deployments/${id}`);

// --- provisioning (setup wizard) ---

export const provisionShuttle = (id: number, data: ProvisionRequest) =>
  post<ProvisionJobStarted>(`/api/admin/fleet/shuttles/${id}/provision`, data);
export const getProvisionStatus = (id: number, jobId: string) =>
  get<ProvisionJobStatus>(`/api/admin/fleet/shuttles/${id}/provision/${jobId}`);

// Multipart upload with progress, so a large installer picked in the
// admin's browser can be streamed through the portal to the shuttle. Uses
// XHR rather than the fetch helper above because only XHR reports upload
// progress, and this is the one request that sends a file, not JSON.
export function uploadInstaller(
  id: number,
  creds: { ssh_user: string; ssh_password: string; ssh_host?: string | null },
  file: File,
  onProgress?: (pct: number) => void,
): Promise<InstallerUploaded> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file);
    form.append("ssh_user", creds.ssh_user);
    form.append("ssh_password", creds.ssh_password);
    if (creds.ssh_host) form.append("ssh_host", creds.ssh_host);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/admin/fleet/shuttles/${id}/upload-installer`);
    xhr.withCredentials = true;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as InstallerUploaded);
        } catch {
          reject(new ApiError(xhr.status, "Unexpected response from the server"));
        }
      } else {
        let detail = xhr.statusText || statusFallbackMessage(xhr.status);
        try {
          detail = extractErrorMessage(JSON.parse(xhr.responseText).detail, detail);
        } catch {
          // response body was not JSON
        }
        if (xhr.status === 413) {
          detail = "The installer is larger than the portal currently accepts — raise nginx client_max_body_size.";
        }
        reject(new ApiError(xhr.status, detail));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "Upload failed — is the network up?"));
    xhr.send(form);
  });
}

export const checkSsh = (id: number, creds: SshCredentials) =>
  post<SshCheckResult>(`/api/admin/fleet/shuttles/${id}/check-ssh`, creds);
export const detectDevices = (id: number, creds: SshCredentials) =>
  post<DetectedDevices>(`/api/admin/fleet/shuttles/${id}/detect-devices`, creds);

export const scanHardware = (id: number, body: SshCredentials & { kind: string }) =>
  post<HardwareScan>(`/api/admin/fleet/shuttles/${id}/scan-hardware`, body);

export const scanDockerPorts = (id: number, creds: SshCredentials) =>
  post<DockerPort[]>(`/api/admin/fleet/shuttles/${id}/scan-docker-ports`, creds);

export const provisionPi = (data: PiProvisionRequest) =>
  post<PiProvisionJobStarted>("/api/admin/fleet/pi/provision", data);
export const getPiProvisionStatus = (jobId: string) =>
  get<ProvisionJobStatus>(`/api/admin/fleet/pi/provision/${jobId}`);

export { ApiError };

// --- admin: usage log & dashboard ---

// Every list endpoint below takes the same shape of filter object, and
// undefined values are dropped rather than sent as the string
// "undefined" - FastAPI would reject those as validation errors.
function query(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

// A type alias rather than an interface, deliberately: only aliases get
// TypeScript's implicit index signature, which is what lets them be
// passed to query() as a Record.
export type UsageFilters = {
  user_id?: number;
  lab_id?: number;
  status?: string;
  access_type?: string;
  date_from?: string;
  date_to?: string;
  search?: string;
  // ISO alpha-2, or "LOCAL" for the lab's own networks. Set when a
  // country is picked on the dashboard map.
  country?: string;
  limit?: number;
  offset?: number;
};

export const getAdminOverview = (days = 365) =>
  get<AdminOverview>(`/api/admin/overview${query({ days })}`);
export const getAdminUsage = (filters: UsageFilters = {}) =>
  get<UsagePage>(`/api/admin/usage${query(filters)}`);
export const getAdminUsageDetail = (reservationId: number) =>
  get<UsageDetail>(`/api/admin/usage/${reservationId}`);

// --- admin: lab completion criteria ---

export const getObjectiveMetrics = () =>
  get<ObjectiveMetricInfo[]>("/api/admin/objective-metrics");
export const getObjectives = (params: { lab_id?: number; access_type?: AccessType } = {}) =>
  get<LabObjective[]>(`/api/admin/objectives${query(params)}`);
export const createObjective = (data: {
  lab_id: number;
  access_type: AccessType;
  key: string;
  label: string;
  metric: ObjectiveMetric;
  target: number;
  order_index?: number;
  is_required?: boolean;
}) => post<LabObjective>("/api/admin/objectives", data);
export const updateObjective = (
  id: number,
  data: Partial<{
    label: string;
    metric: ObjectiveMetric;
    target: number;
    order_index: number;
    is_required: boolean;
    enabled: boolean;
  }>,
) => request<LabObjective>(`/api/admin/objectives/${id}`, { method: "PATCH", body: JSON.stringify(data) });
export const deleteObjective = (id: number) => del<MessageResponse>(`/api/admin/objectives/${id}`);

// --- admin: groups ---

export const getGroups = () => get<Group[]>("/api/admin/groups");
export const getGroupDetail = (id: number) => get<GroupDetail>(`/api/admin/groups/${id}`);
export const createGroup = (data: {
  name: string;
  description?: string | null;
  parent_id?: number | null;
  is_open_for_requests?: boolean;
}) => post<Group>("/api/admin/groups", data);
export const updateGroup = (
  id: number,
  data: Partial<{
    name: string;
    description: string | null;
    parent_id: number | null;
    clear_parent: boolean;
    is_open_for_requests: boolean;
  }>,
) => request<Group>(`/api/admin/groups/${id}`, { method: "PATCH", body: JSON.stringify(data) });
export const deleteGroup = (id: number) => del<MessageResponse>(`/api/admin/groups/${id}`);

// --- experiments inside a board ---
// A layer below board access above: that decides who may hold a board,
// this decides which experiments they may run once they do. Restrictions
// are global, so a block applies on whichever board the experiment
// appears - see backend services/experiments.py.

export const getExperiments = () => get<Experiment[]>("/api/admin/experiments");
export const getGroupExperiments = (groupId: number) =>
  get<ExperimentAccess[]>(`/api/admin/groups/${groupId}/experiments`);
export const setGroupExperiment = (
  groupId: number,
  key: string,
  enabled: boolean,
  reason?: string | null,
) =>
  request<MessageResponse>(`/api/admin/groups/${groupId}/experiments/${key}`, {
    method: "PUT",
    body: JSON.stringify({ enabled, reason: reason ?? null }),
  });
export const getUserExperiments = (userId: number) =>
  get<ExperimentAccess[]>(`/api/admin/users/${userId}/experiments`);
export const setUserExperiment = (
  userId: number,
  key: string,
  enabled: boolean,
  reason?: string | null,
) =>
  request<MessageResponse>(`/api/admin/users/${userId}/experiments/${key}`, {
    method: "PUT",
    body: JSON.stringify({ enabled, reason: reason ?? null }),
  });

// --- group join requests ---
// The applicant's half needs no role: any logged-in account may browse
// the groups that opted in and ask. The review half is instructor-gated
// server-side (see backend routers/group_requests.py).

export const getJoinableGroups = () => get<JoinableGroup[]>("/api/groups/open");
export const getMyJoinRequests = () => get<JoinableGroup[]>("/api/groups/my-requests");
export const applyToGroup = (groupId: number, message: string | null) =>
  post<JoinableGroup>(`/api/groups/${groupId}/join-request`, { message });
export const withdrawJoinRequest = (requestId: number) =>
  del<MessageResponse>(`/api/groups/join-requests/${requestId}`);

/** Defaults to pending server-side, which is the only state that needs
 *  anyone to act; pass a status to look through decided ones. */
export const getJoinRequests = (status: JoinRequestStatus = "pending") =>
  get<JoinRequest[]>(`/api/group-requests?request_status=${status}`);
export const approveJoinRequest = (requestId: number, note?: string | null) =>
  post<JoinRequest>(`/api/group-requests/${requestId}/approve`, { note: note ?? null });
export const rejectJoinRequest = (requestId: number, note?: string | null) =>
  post<JoinRequest>(`/api/group-requests/${requestId}/reject`, { note: note ?? null });

export const addGroupMembers = (id: number, data: { user_ids?: number[]; identifiers?: string[] }) =>
  post<AddMembersResult>(`/api/admin/groups/${id}/members`, data);
export const removeGroupMember = (id: number, userId: number) =>
  del<MessageResponse>(`/api/admin/groups/${id}/members/${userId}`);
export const addGroupInstructors = (id: number, data: { user_ids?: number[]; identifiers?: string[] }) =>
  post<AddMembersResult>(`/api/admin/groups/${id}/instructors`, data);
export const removeGroupInstructor = (id: number, userId: number) =>
  del<MessageResponse>(`/api/admin/groups/${id}/instructors/${userId}`);

export const setUserRole = (userId: number, role: "user" | "instructor") =>
  post<MessageResponse>(`/api/admin/users/${userId}/role`, { role });

// --- admin: quotas ---

export const getQuotas = () => get<Quota[]>("/api/admin/quotas");
export const createQuota = (
  groupId: number,
  data: {
    lab_id: number;
    time_allowed_seconds: number;
    priority?: number;
    initialization_in_accounting?: boolean;
    enabled?: boolean;
  },
) => post<Quota>(`/api/admin/groups/${groupId}/quotas`, data);
export const updateQuota = (
  id: number,
  data: Partial<{
    time_allowed_seconds: number;
    priority: number;
    initialization_in_accounting: boolean;
    enabled: boolean;
  }>,
) => request<Quota>(`/api/admin/quotas/${id}`, { method: "PATCH", body: JSON.stringify(data) });
export const deleteQuota = (id: number) => del<MessageResponse>(`/api/admin/quotas/${id}`);

// --- admin: invitations ---

export const getInvitations = () => get<Invitation[]>("/api/admin/invitations");
export const createInvitation = (data: {
  group_id: number;
  expires_at?: string | null;
  max_uses?: number | null;
  allow_register?: boolean;
}) => post<Invitation>("/api/admin/invitations", data);
export const disableInvitation = (id: number) =>
  post<Invitation>(`/api/admin/invitations/${id}/disable`);
export const deleteInvitation = (id: number) =>
  del<MessageResponse>(`/api/admin/invitations/${id}`);
export const getInvitationRedemptions = (id: number) =>
  get<InvitationRedemption[]>(`/api/admin/invitations/${id}/redemptions`);

// --- invitations (public / self-service) ---

export const getInvitationInfo = (token: string) =>
  get<InvitationInfo>(`/api/invitations/${encodeURIComponent(token)}`);
export const acceptInvitation = (token: string) =>
  post<MessageResponse>(`/api/invitations/${encodeURIComponent(token)}/accept`);

// --- admin: bitstream archive ---

// A type alias rather than an interface, deliberately: only aliases get
// TypeScript's implicit index signature, which is what lets them be
// passed to query() as a Record.
export type BitstreamFilters = {
  lab_id?: number;
  user_id?: number;
  sha256?: string;
  limit?: number;
  offset?: number;
};

export const getBitstreams = (filters: BitstreamFilters = {}) =>
  get<BitstreamPage>(`/api/admin/bitstreams${query(filters)}`);
// A plain link, not a fetch: the browser's own download handling (file
// name, save dialog, progress) is what we want here, and the session
// cookie rides along with the navigation automatically.
export const bitstreamDownloadUrl = (id: number, scope: "admin" | "instructor" = "admin") =>
  `/api/${scope}/bitstreams/${id}/download`;
export const getPlagiarismReport = (labId?: number) =>
  get<PlagiarismReport>(`/api/admin/plagiarism${query({ lab_id: labId })}`);

// --- instructor panel (same views, scoped to your own groups) ---

export const getInstructorOverview = (days = 365) =>
  get<AdminOverview>(`/api/instructor/overview${query({ days })}`);
export const getInstructorUsage = (filters: UsageFilters = {}) =>
  get<UsagePage>(`/api/instructor/usage${query(filters)}`);
export const getInstructorUsageDetail = (reservationId: number) =>
  get<UsageDetail>(`/api/instructor/usage/${reservationId}`);
export const getInstructorGroups = () => get<Group[]>("/api/instructor/groups");
export const getInstructorMembers = () => get<GroupMember[]>("/api/instructor/members");
export const getInstructorBitstreams = (filters: BitstreamFilters = {}) =>
  get<BitstreamPage>(`/api/instructor/bitstreams${query(filters)}`);
export const getInstructorPlagiarism = (labId?: number) =>
  get<PlagiarismReport>(`/api/instructor/plagiarism${query({ lab_id: labId })}`);

// --- announcements ---

export const getAnnouncements = () => get<Announcement[]>("/api/announcements");
export const getAllAnnouncements = () => get<Announcement[]>("/api/announcements/admin");
export const getAnnouncement = (id: number) => get<Announcement>(`/api/announcements/${id}`);
export const announcementImageUrl = (id: number) => `/api/announcements/${id}/image`;

// Either type a title+body, or attach a .md file (title left blank -
// its leading "# Heading" line becomes the title) - see
// routers/announcements.py::create_announcement for why this is one
// call rather than two.
export const createAnnouncement = (data: {
  title?: string;
  body?: string;
  is_active?: boolean;
  mdFile?: File;
  image?: File;
}) => {
  const form = new FormData();
  if (data.title) form.append("title", data.title);
  if (data.body) form.append("body", data.body);
  form.append("is_active", String(data.is_active ?? true));
  if (data.mdFile) form.append("md_file", data.mdFile);
  if (data.image) form.append("image", data.image);
  return postForm<Announcement>("/api/announcements/admin", form);
};

// An image dropped into the editor body, uploaded before the announcement
// itself exists - so it is addressed by the filename that comes back, not
// by an announcement id.
export const uploadAnnouncementMedia = (image: File) => {
  const form = new FormData();
  form.append("image", image);
  return postForm<AnnouncementMedia>("/api/announcements/admin/media", form);
};

export const uploadAnnouncementImage = (id: number, image: File) => {
  const form = new FormData();
  form.append("image", image);
  return postForm<Announcement>(`/api/announcements/admin/${id}/image`, form);
};

export const updateAnnouncement = (
  id: number,
  data: Partial<{ title: string; body: string; is_active: boolean }>,
) => request<Announcement>(`/api/announcements/admin/${id}`, { method: "PATCH", body: JSON.stringify(data) });
export const deleteAnnouncement = (id: number) =>
  del<MessageResponse>(`/api/announcements/admin/${id}`);
