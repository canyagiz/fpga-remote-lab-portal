import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import * as api from "../api/client";
import { ExperimentAccess } from "../api/types";
import { useToast } from "../context/ToastContext";

/**
 * Per-person experiment overrides, shown inside the member detail dialog.
 *
 * The group panel on the Groups page is where this is normally set - a
 * cohort is the unit being taught. This exists for the individual who
 * does not fit their cohort: the resit student who needs the experiment
 * their term skipped, or the one being kept off it for a reason that is
 * about them rather than the course.
 *
 * Blocks arriving through the person's groups are shown but not
 * togglable here: the row belongs to the group, and offering a switch
 * that silently failed would be worse than showing where to go.
 */
export default function UserExperimentsSection({ userId }: { userId: number }) {
  const { showError, showSuccess } = useToast();
  const [entries, setEntries] = useState<ExperimentAccess[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  async function refresh() {
    try {
      setEntries(await api.getUserExperiments(userId));
    } catch {
      setEntries([]);
    }
  }

  useEffect(() => {
    refresh();
  }, [userId]);

  async function toggle(entry: ExperimentAccess) {
    const key = entry.experiment.key;
    let reason: string | null = null;
    if (entry.enabled) {
      reason = prompt(
        `Withhold "${entry.experiment.name}" from this person only.\n\n` +
          `They will see this on the greyed-out button. Optional.`,
        "",
      );
      if (reason === null) return;
    }
    setBusy(key);
    try {
      const result = await api.setUserExperiment(userId, key, !entry.enabled, reason || null);
      showSuccess(result.message);
      await refresh();
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not change that");
    } finally {
      setBusy(null);
    }
  }

  if (!entries.length) return null;

  return (
    <section className="mt-5">
      <h3 className="text-sm font-semibold">Experiments</h3>
      <p className="mt-1 text-xs text-muted-foreground">
        Overrides for this person alone. Anything withheld by one of their groups is shown here too,
        but has to be changed on that group.
      </p>
      <ul className="mt-2 space-y-1.5 text-sm">
        {entries.map((entry) => {
          const inherited = entry.inherited_from_group_id !== null;
          return (
            <li
              key={entry.experiment.key}
              className="flex flex-wrap items-center justify-between gap-2"
              style={{ opacity: entry.enabled ? 1 : 0.6 }}
            >
              <span className="flex flex-wrap items-center gap-2">
                {entry.experiment.name}
                {!entry.enabled && (
                  <Badge variant="outline" className="normal-case">
                    {inherited ? `off via ${entry.inherited_from_group_name}` : "withheld"}
                  </Badge>
                )}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="shrink-0"
                disabled={inherited || busy === entry.experiment.key}
                title={
                  inherited
                    ? `Withheld by ${entry.inherited_from_group_name} - change it on that group`
                    : undefined
                }
                onClick={() => toggle(entry)}
              >
                {entry.enabled ? "Withhold" : "Enable"}
              </Button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
