import {
  AdminEntry,
  Board,
  Deployment,
  Device,
  GapReport,
  DetectedDevices,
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
  ShuttleEnrolled,
  UnclaimedDevice,
  AccessType,
  AdminUserDetail,
  AdminUserSummary,
  ApiError,
  CalendarEntry,
  CaptchaResponse,
  Lab,
  LabAccess,
  LoginResult,
  MessageResponse,
  MyStats,
  Profile,
  PublicProfile,
  Reservation,
  User,
} from "./types";

// FastAPI's own validation errors (422) send `detail` as an ARRAY of
// {loc, msg, type} objects, not a string - passing that straight to
// ApiError's Error-subclass constructor stringified the array as the
// unhelpful "[object Object]" seen in toasts (e.g. the email
// deliverability check's message never actually reached the user).
// A plain string detail (every other error in this app) passes through
// unchanged.
function extractErrorMessage(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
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
    let detail: string = response.statusText;
    try {
      const body = await response.json();
      detail = extractErrorMessage(body.detail, detail);
    } catch {
      // Response body wasn't JSON - fall back to the status text above.
    }
    const retryAfter = response.headers.get("Retry-After");
    throw new ApiError(response.status, detail, retryAfter ? Number(retryAfter) : undefined);
  }

  if (response.status === 204) {
    return undefined as T;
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
  captcha_answer: number;
  csrf_token: string;
  website?: string;
}) => post<LoginResult>("/api/auth/register", { website: "", ...data });

export const login = (username: string, password: string) =>
  post<LoginResult>("/api/auth/login", { username, password });

export const verify2FA = (code: string) => post<User>("/api/auth/verify-2fa", { code });
export const resend2FA = () => post<MessageResponse>("/api/auth/resend-2fa");
export const logout = () => post<MessageResponse>("/api/auth/logout");
export const getMe = () => get<User>("/api/auth/me");

// --- labs ---

export const getLabs = () => get<Lab[]>("/api/labs");
export const accessLab = (id: number) => get<LabAccess>(`/api/labs/${id}/access`);

// --- reservations ---

export const getMyReservations = () => get<Reservation[]>("/api/reservations/mine");

export const makeReservation = (
  labId: number,
  date: string,
  time: string,
  accessType: AccessType,
) =>
  post<Reservation>("/api/reservations", {
    lab_id: labId,
    reservation_date: date,
    reservation_time: time,
    access_type: accessType,
  });

export const accessNow = (labId: number, accessType: AccessType) =>
  post<Reservation>("/api/reservations/access-now", { lab_id: labId, access_type: accessType });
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

// --- fleet inventory (admin) ---

export const getShuttles = () => get<Shuttle[]>("/api/admin/fleet/shuttles");
// The response carries the agent token in plaintext - it is the only
// time the server will ever produce it, so the caller must show it to
// the admin rather than discard it.
export const enrolShuttle = (name: string, role = "worker") =>
  post<ShuttleEnrolled>("/api/admin/fleet/shuttles", { name, role });
export const rotateShuttleToken = (id: number) =>
  post<ShuttleEnrolled>(`/api/admin/fleet/shuttles/${id}/rotate-token`);
export const setShuttleAddress = (id: number, address: string) =>
  put<Shuttle>(`/api/admin/fleet/shuttles/${id}/address`, { address });
export const deleteShuttle = (id: number) =>
  del<MessageResponse>(`/api/admin/fleet/shuttles/${id}`);

export const getFleetDevices = (opts: { includeAbsent?: boolean; shuttleId?: number } = {}) => {
  const params = new URLSearchParams();
  if (opts.includeAbsent) params.set("include_absent", "true");
  if (opts.shuttleId !== undefined) params.set("shuttle_id", String(opts.shuttleId));
  const qs = params.toString();
  return get<Device[]>(`/api/admin/fleet/devices${qs ? `?${qs}` : ""}`);
};
export const getUnclaimedDevices = () =>
  get<UnclaimedDevice[]>("/api/admin/fleet/boards/unclaimed");

export const getBoards = () => get<Board[]>("/api/admin/fleet/boards");
export const registerBoard = (data: {
  label: string;
  family: string;
  programmer_serial: string;
  expected_idcode?: string | null;
  video_capture_serial?: string | null;
  gpio_endpoint?: string | null;
  notes?: string | null;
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
        let detail = xhr.statusText || `Upload failed (HTTP ${xhr.status})`;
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

export const provisionPi = (data: PiProvisionRequest) =>
  post<PiProvisionJobStarted>("/api/admin/fleet/pi/provision", data);
export const getPiProvisionStatus = (jobId: string) =>
  get<ProvisionJobStatus>(`/api/admin/fleet/pi/provision/${jobId}`);

export { ApiError };
