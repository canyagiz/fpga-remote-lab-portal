import { Link, useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { useAuth } from "../context/AuthContext";
import { useAuthDialog } from "../context/AuthDialogContext";

export default function Navbar() {
  const { user, logout } = useAuth();
  const { openLogin, openRegister } = useAuthDialog();
  const navigate = useNavigate();

  async function handleLogout() {
    await logout();
    navigate("/");
  }

  return (
    <nav className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-card px-7 py-3">
      {/* LICENSE (Branding & Attribution Requirement, item 1): the FPGA
          Vision Remote Lab logo and the Hochschule Bonn-Rhein-Sieg logo
          below must not be removed, replaced, resized down, or hidden in
          any deployment. */}
      <div className="flex items-center gap-4">
        <Link to="/" className="flex flex-col items-center gap-0.5">
          <img src="/favicon.png" alt="FPGA Remote Lab" className="h-11 w-auto" />
          <span className="flex flex-col items-center whitespace-nowrap text-[9px] leading-tight">
            <span className="font-bold text-foreground">FPGA Vision</span>
            <span className="text-muted-foreground">Remote Lab</span>
          </span>
        </Link>
        <span className="h-11 w-px bg-border" />
        <a href="https://www.h-brs.de/de" target="_blank" rel="noopener noreferrer">
          <img src="/bonn-logo.png" alt="Hochschule Bonn-Rhein-Sieg" className="h-11 w-auto" />
        </a>
      </div>
      <div className="flex items-center gap-5 text-sm">
        {user ? (
          <>
            <Link to="/dashboard" className="font-medium text-muted-foreground hover:text-foreground">
              Dashboard
            </Link>
            <Link to="/calendar" className="font-medium text-muted-foreground hover:text-foreground">
              Calendar
            </Link>
            {/* One "Admin" entry rather than one per surface - the admin
                pages carry their own tab bar (components/AdminNav.tsx),
                so adding a section there no longer means another link in
                the bar every student also reads. */}
            {user.role === "admin" && (
              <Link to="/admin" className="font-medium text-muted-foreground hover:text-foreground">
                Admin
              </Link>
            )}
            {user.role === "instructor" && (
              <Link to="/instructor" className="font-medium text-muted-foreground hover:text-foreground">
                Instructor
              </Link>
            )}
            <Link
              to="/profile"
              className="border-l border-border pl-4 font-medium text-muted-foreground hover:text-foreground"
            >
              {user.username}
            </Link>
            <Button
              variant="outline"
              size="lg"
              onClick={handleLogout}
              className="h-12 border-blue-600 px-8 text-base text-foreground shadow-sm shadow-blue-600/30 hover:bg-blue-600/5"
            >
              Log out
            </Button>
          </>
        ) : (
          <>
            <Button
              variant="outline"
              size="lg"
              onClick={openLogin}
              className="h-12 border-blue-600 px-8 text-base text-foreground shadow-sm shadow-blue-600/30 hover:bg-blue-600/5"
            >
              Sign in
            </Button>
            <Button
              size="lg"
              onClick={openRegister}
              className="h-12 bg-blue-600 px-8 text-base hover:bg-blue-700"
            >
              Register
            </Button>
          </>
        )}
      </div>
    </nav>
  );
}
