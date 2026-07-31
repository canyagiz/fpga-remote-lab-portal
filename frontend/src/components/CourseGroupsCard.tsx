import { Check, Clock, Users, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import * as api from "../api/client";
import { JoinableGroup } from "../api/types";
import { useToast } from "../context/ToastContext";

/**
 * The student's half of group membership: which courses they can ask to
 * join, and where an application stands.
 *
 * Renders nothing at all when there is nothing to show - no open groups
 * and no applications of their own. On an installation that has never
 * opened a group this card simply does not exist, rather than sitting on
 * everyone's profile explaining a feature nobody here uses.
 *
 * Two lists are merged rather than one: /groups/open stops listing a
 * group once it closes its door, which would make a pending application
 * to it vanish from under the person waiting on it, so /groups/my-requests
 * is folded in to keep their own applications visible regardless.
 */
export default function CourseGroupsCard() {
  const { showError, showSuccess } = useToast();
  const [entries, setEntries] = useState<JoinableGroup[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);

  async function refresh() {
    try {
      const [open, mine] = await Promise.all([
        api.getJoinableGroups(),
        api.getMyJoinRequests(),
      ]);
      // Keyed by group so a group appearing in both lists shows once. The
      // /open entry wins on description, the /my-requests entry on state -
      // in practice they agree, but a group that closed while an
      // application was pending only exists in the second.
      const merged = new Map<number, JoinableGroup>();
      for (const entry of open) merged.set(entry.id, entry);
      for (const entry of mine) merged.set(entry.id, { ...merged.get(entry.id), ...entry });
      setEntries([...merged.values()].sort((a, b) => a.name.localeCompare(b.name)));
    } catch {
      // A guest, or an installation with no open groups - either way this
      // card has nothing to say and stays hidden.
      setEntries([]);
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function apply(entry: JoinableGroup) {
    const message = prompt(
      `Ask to join "${entry.name}".\n\n` +
        `Add a note for whoever reviews this - your course, your matriculation ` +
        `number, why you need access. Optional, but it is what they will judge by.`,
      "",
    );
    if (message === null) return;
    setBusyId(entry.id);
    try {
      await api.applyToGroup(entry.id, message || null);
      showSuccess(`Request sent - an instructor will review it`);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not send that request");
    } finally {
      setBusyId(null);
    }
  }

  async function withdraw(entry: JoinableGroup) {
    if (entry.request_id === null) return;
    setBusyId(entry.id);
    try {
      await api.withdrawJoinRequest(entry.request_id);
      showSuccess("Request withdrawn");
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not withdraw that request");
    } finally {
      setBusyId(null);
    }
  }

  if (!loaded || entries.length === 0) return null;

  return (
    <Card className="mt-6">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-lg">
          <Users className="size-4.5 text-muted-foreground" />
          Course groups
        </CardTitle>
        <CardDescription>
          Some boards are reserved for specific courses. Joining the right group is what makes them
          appear on your Boards page.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {entries.map((entry) => (
          <div
            key={entry.id}
            className="flex flex-wrap items-start justify-between gap-3 border-b border-border/60 pb-3 last:border-0 last:pb-0"
          >
            <div className="min-w-0">
              <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
                {entry.name}
                {entry.is_member && (
                  <Badge variant="success" className="normal-case">
                    <Check className="mr-1 size-3" />
                    joined
                  </Badge>
                )}
                {!entry.is_member && entry.request_status === "pending" && (
                  <Badge variant="secondary" className="normal-case">
                    <Clock className="mr-1 size-3" />
                    awaiting review
                  </Badge>
                )}
                {!entry.is_member && entry.request_status === "rejected" && (
                  <Badge variant="outline" className="normal-case">
                    <X className="mr-1 size-3" />
                    declined
                  </Badge>
                )}
              </p>
              {entry.description && (
                <p className="text-xs text-muted-foreground">{entry.description}</p>
              )}
              {entry.decision_note && (
                <p className="mt-1 text-xs italic text-muted-foreground">
                  Reason given: {entry.decision_note}
                </p>
              )}
            </div>

            <div className="shrink-0">
              {entry.is_member ? null : entry.request_status === "pending" ? (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busyId === entry.id}
                  onClick={() => withdraw(entry)}
                >
                  Withdraw
                </Button>
              ) : (
                <Button size="sm" disabled={busyId === entry.id} onClick={() => apply(entry)}>
                  {entry.request_status === "rejected" ? "Ask again" : "Ask to join"}
                </Button>
              )}
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
