import { Navigate, Route, Routes } from "react-router-dom";
import AuthDialog from "./components/AuthDialog";
import Navbar from "./components/Navbar";
import ProtectedRoute from "./components/ProtectedRoute";
import { useAuth } from "./context/AuthContext";
import AdminBitstreamsPage from "./pages/AdminBitstreamsPage";
import AdminAnnouncementsPage from "./pages/AdminAnnouncementsPage";
import AnnouncementDetailPage from "./pages/AnnouncementDetailPage";
import AdminObjectivesPage from "./pages/AdminObjectivesPage";
import AdminDashboardPage from "./pages/AdminDashboardPage";
import AdminGroupsPage from "./pages/AdminGroupsPage";
import AdminSettingsPage from "./pages/AdminSettingsPage";
import AdminUsagePage from "./pages/AdminUsagePage";
import AdminUsersPage from "./pages/AdminUsersPage";
import ArtyVideoExperimentPage from "./pages/ArtyVideoExperimentPage";
import CalendarPage from "./pages/CalendarPage";
import DashboardPage from "./pages/DashboardPage";
import FleetGraphPage from "./pages/FleetGraphPage";
import FleetPage from "./pages/FleetPage";
import HomePage from "./pages/HomePage";
import InstructorPage from "./pages/InstructorPage";
import InvitePage from "./pages/InvitePage";
import ProfilePage from "./pages/ProfilePage";
import UserProfilePage from "./pages/UserProfilePage";

export default function App() {
  const { user, loading } = useAuth();

  if (loading) return <p className="p-6 text-sm text-muted-foreground">Loading...</p>;

  return (
    <>
      <Navbar />
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route
          path="/announcements/:id"
          element={
            <ProtectedRoute>
              <AnnouncementDetailPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/dashboard"
          element={
            <ProtectedRoute>
              <DashboardPage />
            </ProtectedRoute>
          }
        />
        {/* Boards now live inline on the dashboard, under "My reservations" -
            both paths are kept as redirects so existing links/bookmarks and
            the hardware container's back-URL still land somewhere valid. */}
        <Route path="/boards" element={<Navigate to="/dashboard" replace />} />
        <Route path="/labs" element={<Navigate to="/dashboard" replace />} />
        {/* Design preview only (see ArtyVideoExperimentPage.tsx) - not a
            real hardware-backed access mode yet. */}
        <Route
          path="/labs/:labId/video-preview"
          element={
            <ProtectedRoute>
              <ArtyVideoExperimentPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/calendar"
          element={
            <ProtectedRoute>
              <CalendarPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/profile"
          element={
            <ProtectedRoute>
              <ProfilePage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/users/:username"
          element={
            <ProtectedRoute>
              <UserProfilePage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/fleet/graph"
          element={
            <ProtectedRoute adminOnly>
              <FleetGraphPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/fleet"
          element={
            <ProtectedRoute adminOnly>
              <FleetPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/users"
          element={
            <ProtectedRoute adminOnly>
              <AdminUsersPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/usage"
          element={
            <ProtectedRoute adminOnly>
              <AdminUsagePage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/groups"
          element={
            <ProtectedRoute adminOnly>
              <AdminGroupsPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/objectives"
          element={
            <ProtectedRoute adminOnly>
              <AdminObjectivesPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/announcements"
          element={
            <ProtectedRoute adminOnly>
              <AdminAnnouncementsPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/bitstreams"
          element={
            <ProtectedRoute adminOnly>
              <AdminBitstreamsPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/settings"
          element={
            <ProtectedRoute adminOnly>
              <AdminSettingsPage />
            </ProtectedRoute>
          }
        />
        {/* Listed after the more specific /admin/* routes above so it
            matches only the bare path. */}
        <Route
          path="/admin"
          element={
            <ProtectedRoute adminOnly>
              <AdminDashboardPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/instructor"
          element={
            <ProtectedRoute staffOnly>
              <InstructorPage />
            </ProtectedRoute>
          }
        />
        {/* Public on purpose: the whole point of an invitation link is
            that it works for someone who has no account yet. */}
        <Route path="/invite/:token" element={<InvitePage />} />
        <Route path="*" element={<Navigate to={user ? "/dashboard" : "/"} replace />} />
      </Routes>
      <AuthDialog />
    </>
  );
}
