import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import HeroVideo from "../components/HeroVideo";
import PartnersMarquee from "../components/PartnersMarquee";
import { useAuth } from "../context/AuthContext";
import * as api from "../api/client";
import { Announcement } from "../api/types";
import { Megaphone, BookOpen } from "lucide-react";

export default function HomePage() {
  const { user } = useAuth();
  const [announcements, setAnnouncements] = useState<Announcement[]>([]);

  useEffect(() => {
    if (!user) return;
    api.getAnnouncements().then(setAnnouncements).catch(() => {});
  }, [user]);

  return (
    <div className="mx-auto max-w-5xl px-6">
      <section className="py-16 text-center sm:py-24">
        <HeroVideo />
        <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">FPGA Remote Lab</h1>
        <p className="mx-auto mt-3 max-w-md text-muted-foreground">
          Reserve real FPGA hardware and run your experiments remotely - no need to be on campus.
        </p>
        {user && (
          <div className="mt-8 flex justify-center gap-3">
            <Button asChild size="lg">
              <Link to="/dashboard">Go to dashboard</Link>
            </Button>
            <Button asChild size="lg" variant="secondary">
              <Link to="/calendar">View calendar</Link>
            </Button>
          </div>
        )}

        {/* LICENSE (Branding & Attribution Requirement, item 2): entries here
            are additive only - see src/config/partners.ts. */}
        <PartnersMarquee />
      </section>

      {/* Always present for a logged-in user, even with nothing to show:
          a heading that comes and goes makes the page look broken, and
          "nothing announced" is itself worth saying. Still hidden from
          logged-out visitors, who never get the list in the first place. */}
      {user && (
        <section className="pb-10">
          <h2 className="mb-4 flex items-center gap-2 text-lg font-semibold">
            <Megaphone className="h-5 w-5 text-primary" />
            Announcements
          </h2>
          {announcements.length === 0 ? (
            <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border bg-muted/20 px-6 py-10 text-center">
              <Megaphone className="h-7 w-7 text-muted-foreground/40" />
              <p className="text-sm font-medium">No announcements right now</p>
              <p className="max-w-sm text-sm text-muted-foreground">
                Maintenance windows, new labs and term reminders show up here when there are any.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-4">
              {announcements.map((a) => (
                <Link key={a.id} to={`/announcements/${a.id}`} className="group block">
                  <Card className="h-full overflow-hidden transition-shadow hover:shadow-md">
                    <div className="aspect-square w-full overflow-hidden bg-muted">
                      {a.has_image ? (
                        <img
                          src={api.announcementImageUrl(a.id)}
                          alt=""
                          className="h-full w-full object-cover transition-transform group-hover:scale-105"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center">
                          <Megaphone className="h-8 w-8 text-muted-foreground/40" />
                        </div>
                      )}
                    </div>
                    <CardContent className="p-3">
                      <p className="line-clamp-2 text-sm font-medium">{a.title}</p>
                    </CardContent>
                  </Card>
                </Link>
              ))}
            </div>
          )}
        </section>
      )}

      {/* Placeholder content - to be replaced once the hardware-access
          layer and lab catalog (Faz 4/5) land. */}
      <section className="grid gap-5 pb-16 sm:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle>Reserve a slot</CardTitle>
          </CardHeader>
          <CardContent>
            <p className="text-sm text-muted-foreground">
              Book a lab for a specific time, or join the queue for immediate access.
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Work from anywhere</CardTitle>
          </CardHeader>
          <CardContent>
            <p className="text-sm text-muted-foreground">
              Access lab hardware from your browser - on campus or off.
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Secure by default</CardTitle>
          </CardHeader>
          <CardContent>
            <p className="text-sm text-muted-foreground">
              Email verification on signup and session-based authentication protect every account.
            </p>
          </CardContent>
        </Card>
      </section>

      {/* Static reference doc (setup + interface guide for all 4 repos),
          served as-is from frontend/public/ - not app content, so it isn't
          gated behind login like Announcements above. */}
      <section className="border-t border-border py-12 text-center">
        <BookOpen className="mx-auto h-6 w-6 text-muted-foreground/50" />
        <h2 className="mt-3 text-lg font-semibold">For Developers</h2>
        <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">
          Setup instructions and an interface walkthrough for all four repositories behind this
          lab - the portal, the hardware containers, the fleet agent and the board companions.
        </p>
        <Button asChild variant="outline" className="mt-5">
          <a href="/developer-manual.html" target="_blank" rel="noopener noreferrer">
            Go to Developer Manual
          </a>
        </Button>
      </section>
    </div>
  );
}
