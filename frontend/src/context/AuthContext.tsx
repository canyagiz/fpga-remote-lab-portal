import { createContext, ReactNode, useContext, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import * as api from "../api/client";
import { User } from "../api/types";
import { useToast } from "./ToastContext";

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<{ requires2FA: boolean }>;
  loginAsGuest: () => Promise<void>;
  verify2FA: (code: string) => Promise<void>;
  resend2FA: () => Promise<void>;
  logout: () => Promise<void>;
  /** Re-fetches the signed-in user from the server - for a flow that just
   * got the browser signed in (a Set-Cookie session) without going through
   * one of the functions above, e.g. registration completing straight away
   * because email verification is switched off site-wide. */
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();
  const { showError } = useToast();
  // Guards against every in-flight poll that hits the same invalidated
  // session firing its own redirect/toast - only the first one should act.
  // Cleared again on the next successful login, so a later kick-out (a
  // different device logging in again) still gets caught.
  const sessionEndedRef = useRef(false);

  useEffect(() => {
    api.setUnauthorizedHandler((detail) => {
      if (sessionEndedRef.current) return;
      // A 401 here doesn't always mean "you got kicked out" - it's also
      // the normal response to the initial getMe() check for a visitor
      // who was never signed in. Only react when we actually had a
      // signed-in user a moment ago.
      if (user === null) return;
      sessionEndedRef.current = true;
      setUser(null);
      // Surfaces the backend's own reason (e.g. "signed in from another
      // device") - see deps.py::get_current_user - rather than a generic
      // frontend guess at why the session ended.
      showError(detail);
      navigate("/");
    });
    return () => api.setUnauthorizedHandler(null);
  }, [user, navigate, showError]);

  useEffect(() => {
    api
      .getMe()
      .then(setUser)
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, []);

  async function login(username: string, password: string) {
    const result = await api.login(username, password);
    if (!result.require_2fa) {
      sessionEndedRef.current = false;
      setUser(await api.getMe());
    }
    return { requires2FA: result.require_2fa };
  }

  async function loginAsGuest() {
    // Never requires 2FA (see start_guest_session) - straight to signed in.
    await api.loginAsGuest();
    sessionEndedRef.current = false;
    setUser(await api.getMe());
  }

  async function verify2FA(code: string) {
    const verifiedUser = await api.verify2FA(code);
    sessionEndedRef.current = false;
    setUser(verifiedUser);
  }

  async function resend2FA() {
    await api.resend2FA();
  }

  async function logout() {
    await api.logout();
    setUser(null);
  }

  async function refreshUser() {
    sessionEndedRef.current = false;
    setUser(await api.getMe());
  }

  return (
    <AuthContext.Provider
      value={{ user, loading, login, loginAsGuest, verify2FA, resend2FA, logout, refreshUser }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
