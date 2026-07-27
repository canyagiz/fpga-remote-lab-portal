import { ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";

// This only hides UI - the real authorization boundary is the backend's
// require_admin dependency on each endpoint. A curious user flipping this
// check in devtools gains nothing, since the API still checks server-side.

export default function ProtectedRoute({
  children,
  adminOnly = false,
  staffOnly = false,
}: {
  children: ReactNode;
  adminOnly?: boolean;
  // Instructor *or* admin - the instructor panel is scoped server-side to
  // the groups the caller teaches, and an admin opening it simply sees
  // everything, so there is no reason to keep them out.
  staffOnly?: boolean;
}) {
  const { user, loading } = useAuth();

  if (loading) return <p className="p-6 text-sm text-muted-foreground">Loading...</p>;
  if (!user) return <Navigate to="/" replace />;
  if (adminOnly && user.role !== "admin") return <Navigate to="/dashboard" replace />;
  if (staffOnly && user.role !== "admin" && user.role !== "instructor")
    return <Navigate to="/dashboard" replace />;

  return <>{children}</>;
}
