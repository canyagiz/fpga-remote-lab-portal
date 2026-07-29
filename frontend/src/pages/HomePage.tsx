import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import HeroVideo from "../components/HeroVideo";
import PartnersMarquee from "../components/PartnersMarquee";
import { useAuth } from "../context/AuthContext";
import * as api from "../api/client";
import { Announcement } from "../api/types";
import { Megaphone } from "lucide-react";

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

      {/* Only rendered once there is something to say - an empty
          announcements list leaves no trace on the page. */}
      {announcements.length > 0 && (
        <section className="pb-10">
          <h2 className="mb-4 flex items-center gap-2 text-lg font-semibold">
            <Megaphone className="h-5 w-5 text-primary" />
            Announcements
          </h2>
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
    </div>
  );
}
