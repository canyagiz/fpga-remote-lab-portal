import { NavLink } from "react-router-dom";

/**
 * Sub-navigation shared by the admin pages.
 *
 * Kept out of the main navbar: there are now six admin surfaces, and
 * putting each one in the top bar would bury the two links a student
 * actually uses (Dashboard, Calendar) under staff tooling.
 */
const TABS = [
  { to: "/admin", label: "Overview", end: true },
  { to: "/admin/usage", label: "Usage log" },
  { to: "/admin/groups", label: "Groups" },
  { to: "/admin/objectives", label: "Criteria" },
  { to: "/admin/announcements", label: "Announcements" },
  { to: "/admin/bitstreams", label: "Bitstreams" },
  { to: "/admin/users", label: "Members" },
  { to: "/admin/fleet", label: "Fleet" },
  { to: "/admin/settings", label: "Settings" },
];

export default function AdminNav() {
  return (
    <nav className="mb-6 flex flex-wrap gap-1 border-b border-border">
      {TABS.map((tab) => (
        <NavLink
          key={tab.to}
          to={tab.to}
          end={tab.end}
          className={({ isActive }) =>
            `-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors ${
              isActive
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`
          }
        >
          {tab.label}
        </NavLink>
      ))}
    </nav>
  );
}
