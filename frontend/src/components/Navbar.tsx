import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Menu, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import * as api from "../api/client";
import { useAuth } from "../context/AuthContext";
import { useAuthDialog } from "../context/AuthDialogContext";
import { useToast } from "../context/ToastContext";

export default function Navbar() {
  const { user, logout, loginAsGuest } = useAuth();
  const { openLogin, openRegister } = useAuthDialog();
  const { showError } = useToast();
  const navigate = useNavigate();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [guestLoading, setGuestLoading] = useState(false);

  async function handleLogout() {
    setMobileMenuOpen(false);
    await logout();
    navigate("/");
  }

  async function handleTryDemo() {
    setGuestLoading(true);
    try {
      await loginAsGuest();
      navigate("/dashboard");
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not start a demo session");
    } finally {
      setGuestLoading(false);
    }
  }

  function closeMobileMenu() {
    setMobileMenuOpen(false);
  }

  return (
    <nav className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b border-border bg-card px-3 py-2 sm:gap-4 sm:px-7 sm:py-3">
      {/* LICENSE (Branding & Attribution Requirement, item 1): the FPGA
          Vision Remote Lab logo and the Hochschule Bonn-Rhein-Sieg logo
          below must not be removed, replaced, resized down, or hidden in
          any deployment. Both logo images stay visible (just smaller) at
          every breakpoint - only the small "FPGA Vision / Remote Lab"
          wordmark caption (added separately, not part of that
          requirement) drops on narrow screens to keep this row from
          overflowing/overlapping. */}
      <div className="flex min-w-0 items-center gap-2 sm:gap-4">
        <Link to="/" className="flex shrink-0 flex-col items-center gap-0.5">
          <img src="/favicon.png" alt="FPGA Remote Lab" className="h-8 w-auto sm:h-11" />
          <span className="hidden whitespace-nowrap text-[9px] leading-tight sm:flex sm:flex-col sm:items-center">
            <span className="font-bold text-foreground">FPGA Vision</span>
            <span className="text-muted-foreground">Remote Lab</span>
          </span>
        </Link>
        <span className="h-8 w-px shrink-0 bg-border sm:h-11" />
        <a href="https://www.h-brs.de/de" target="_blank" rel="noopener noreferrer">
          <img src="/bonn-logo.png" alt="Hochschule Bonn-Rhein-Sieg" className="h-8 w-auto sm:h-11" />
        </a>
      </div>

      {!user && (
        // Logged out: three buttons, no crowding problem - stays inline
        // (smaller) at every breakpoint, no hamburger needed. Try Demo is
        // weakest-commitment first (ghost, no border) so it doesn't
        // compete visually with Register, the strongest ask.
        <div className="flex shrink-0 items-center gap-1 sm:gap-3">
          <Button
            variant="ghost"
            onClick={handleTryDemo}
            disabled={guestLoading}
            className="h-8 px-2 text-xs text-muted-foreground hover:text-foreground sm:h-12 sm:px-5 sm:text-base"
          >
            {guestLoading ? "Starting…" : "Try Demo"}
          </Button>
          <Button
            variant="outline"
            onClick={openLogin}
            className="h-8 border-blue-600 px-3 text-xs text-foreground shadow-sm shadow-blue-600/30 hover:bg-blue-600/5 sm:h-12 sm:px-8 sm:text-base"
          >
            Sign in
          </Button>
          <Button
            onClick={openRegister}
            className="h-8 bg-blue-600 px-3 text-xs hover:bg-blue-700 sm:h-12 sm:px-8 sm:text-base"
          >
            Register
          </Button>
        </div>
      )}

      {user && (
        <>
          {/* Desktop: links inline, exactly as before the mobile redesign.
              Hidden below sm - the hamburger button covers that range. */}
          <div className="hidden shrink-0 items-center gap-5 text-sm sm:flex">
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
              onClick={handleLogout}
              className="h-12 border-blue-600 px-8 text-base text-foreground shadow-sm shadow-blue-600/30 hover:bg-blue-600/5"
            >
              Log out
            </Button>
          </div>

          {/* Mobile: the same links collapse behind this one icon. */}
          <button
            type="button"
            onClick={() => setMobileMenuOpen((open) => !open)}
            className="shrink-0 rounded-md p-2 text-foreground hover:bg-secondary sm:hidden"
            aria-label={mobileMenuOpen ? "Close menu" : "Open menu"}
            aria-expanded={mobileMenuOpen}
          >
            {mobileMenuOpen ? <X className="size-6" /> : <Menu className="size-6" />}
          </button>

          {mobileMenuOpen && (
            <div className="absolute inset-x-0 top-full z-20 flex flex-col gap-1 border-b border-border bg-card p-4 shadow-md sm:hidden">
              <Link
                to="/dashboard"
                onClick={closeMobileMenu}
                className="rounded-md px-3 py-2 font-medium text-muted-foreground hover:bg-secondary hover:text-foreground"
              >
                Dashboard
              </Link>
              <Link
                to="/calendar"
                onClick={closeMobileMenu}
                className="rounded-md px-3 py-2 font-medium text-muted-foreground hover:bg-secondary hover:text-foreground"
              >
                Calendar
              </Link>
              {user.role === "admin" && (
                <Link
                  to="/admin"
                  onClick={closeMobileMenu}
                  className="rounded-md px-3 py-2 font-medium text-muted-foreground hover:bg-secondary hover:text-foreground"
                >
                  Admin
                </Link>
              )}
              {user.role === "instructor" && (
                <Link
                  to="/instructor"
                  onClick={closeMobileMenu}
                  className="rounded-md px-3 py-2 font-medium text-muted-foreground hover:bg-secondary hover:text-foreground"
                >
                  Instructor
                </Link>
              )}
              <Button
                variant="outline"
                onClick={handleLogout}
                className="mt-1 h-11 border-blue-600 text-foreground shadow-sm shadow-blue-600/30 hover:bg-blue-600/5"
              >
                Log out
              </Button>
            </div>
          )}
        </>
      )}
    </nav>
  );
}
