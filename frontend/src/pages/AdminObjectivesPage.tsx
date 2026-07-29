import { FormEvent, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import AdminNav from "../components/AdminNav";
import * as api from "../api/client";
import { AccessType, Lab, LabObjective, ObjectiveMetric, ObjectiveMetricInfo } from "../api/types";
import { useToast } from "../context/ToastContext";

/** Suggest a key from the label, so the field is one less thing to think
 *  about - it is only an identifier, and it is fixed once created. */
function slugify(label: string): string {
  return label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 50);
}

export default function AdminObjectivesPage() {
  const { showError, showSuccess } = useToast();

  const [labs, setLabs] = useState<Lab[]>([]);
  const [metrics, setMetrics] = useState<ObjectiveMetricInfo[]>([]);
  const [objectives, setObjectives] = useState<LabObjective[]>([]);
  const [labId, setLabId] = useState<number | null>(null);
  const [mode, setMode] = useState<AccessType>("demo");

  const [label, setLabel] = useState("");
  const [metric, setMetric] = useState<ObjectiveMetric>("inference_completed");
  const [target, setTarget] = useState("1");
  const [isRequired, setIsRequired] = useState(true);

  async function refresh(currentLabId: number, currentMode: AccessType) {
    try {
      setObjectives(await api.getObjectives({ lab_id: currentLabId, access_type: currentMode }));
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load criteria");
    }
  }

  useEffect(() => {
    api
      .getLabs()
      .then((list) => {
        setLabs(list);
        if (list.length) setLabId(list[0].id);
      })
      .catch(() => setLabs([]));
    api.getObjectiveMetrics().then(setMetrics).catch(() => setMetrics([]));
  }, []);

  useEffect(() => {
    if (labId !== null) refresh(labId, mode);
  }, [labId, mode]);

  async function run(action: () => Promise<unknown>, success: string) {
    try {
      await action();
      showSuccess(success);
      if (labId !== null) await refresh(labId, mode);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "That did not work");
    }
  }

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (labId === null || !label.trim()) return;
    const text = label.trim();
    const key = slugify(text) || `objective_${objectives.length + 1}`;
    setLabel("");
    await run(
      () =>
        api.createObjective({
          lab_id: labId,
          access_type: mode,
          key,
          label: text,
          metric,
          target: Number(target) || 1,
          order_index: objectives.length + 1,
          is_required: isRequired,
        }),
      "Criterion added",
    );
  }

  async function handleDelete(objective: LabObjective) {
    if (
      !confirm(
        `Delete "${objective.label}"?\n\nSessions already recorded keep their tallies, but this criterion stops being shown or required.`,
      )
    )
      return;
    await run(() => api.deleteObjective(objective.id), "Criterion deleted");
  }

  const selectedMetric = metrics.find((m) => m.metric === metric);
  const requiredCount = objectives.filter((o) => o.is_required && o.enabled).length;

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />

      <div className="mb-6">
        <h1 className="text-2xl font-semibold">Completion criteria</h1>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          What a student has to actually do before a session counts as finished. Progress is
          measured from the work that reaches the board itself, shown live in the lab, and
          recorded in the usage log. A board with no criteria behaves exactly as it did before:
          nothing is shown, nothing is required.
        </p>
      </div>

      <div className="mb-6 flex flex-wrap items-end gap-3">
        <label className="text-sm">
          <span className="mb-1 block text-muted-foreground">Board</span>
          <select
            className="h-9 rounded-md border border-border bg-background px-3 text-sm"
            value={labId ?? ""}
            onChange={(e) => setLabId(Number(e.target.value))}
          >
            {labs.map((lab) => (
              <option key={lab.id} value={lab.id}>
                {lab.name}
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-muted-foreground">Mode</span>
          <select
            className="h-9 rounded-md border border-border bg-background px-3 text-sm"
            value={mode}
            onChange={(e) => setMode(e.target.value as AccessType)}
          >
            <option value="demo">Demo</option>
            <option value="lab">Lab</option>
          </select>
        </label>
        <p className="pb-2 text-sm text-muted-foreground">
          {requiredCount
            ? `${requiredCount} required criteri${requiredCount === 1 ? "on" : "a"} for this mode`
            : "No criteria yet - this mode currently completes on any session"}
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <div className="rounded-lg border border-border bg-card p-4">
          {objectives.length ? (
            <ul className="flex flex-col gap-3">
              {objectives.map((objective) => (
                <li
                  key={objective.id}
                  className="flex flex-wrap items-center gap-3 rounded-md border border-border p-3"
                >
                  <div className="min-w-[220px] flex-1">
                    <p className="text-sm font-medium">{objective.label}</p>
                    <p className="text-xs text-muted-foreground">
                      {metrics.find((m) => m.metric === objective.metric)?.label ?? objective.metric}
                      {" · "}
                      {objective.key}
                    </p>
                  </div>
                  <label className="text-xs text-muted-foreground">
                    Target
                    <Input
                      type="number"
                      min={1}
                      max={100}
                      className="ml-2 inline-block h-8 w-20"
                      defaultValue={objective.target}
                      onBlur={(e) => {
                        const value = Number(e.target.value);
                        if (value && value !== objective.target)
                          run(
                            () => api.updateObjective(objective.id, { target: value }),
                            "Target updated",
                          );
                      }}
                    />
                  </label>
                  <label className="flex items-center gap-1 text-xs text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={objective.is_required}
                      onChange={(e) =>
                        run(
                          () =>
                            api.updateObjective(objective.id, { is_required: e.target.checked }),
                          "Criterion updated",
                        )
                      }
                    />
                    Required
                  </label>
                  <label className="flex items-center gap-1 text-xs text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={objective.enabled}
                      onChange={(e) =>
                        run(
                          () => api.updateObjective(objective.id, { enabled: e.target.checked }),
                          "Criterion updated",
                        )
                      }
                    />
                    Enabled
                  </label>
                  <Button variant="ghost" size="sm" onClick={() => handleDelete(objective)}>
                    Delete
                  </Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="py-8 text-center text-sm text-muted-foreground">
              No criteria for this board and mode yet.
            </p>
          )}
        </div>

        <form onSubmit={handleCreate} className="rounded-lg border border-border bg-card p-4">
          <h2 className="mb-3 text-sm font-semibold">Add a criterion</h2>
          <label className="mb-3 block text-sm">
            <span className="mb-1 block text-muted-foreground">What the student sees</span>
            <Input
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="Run at least 5 inferences on the FPGA"
            />
          </label>
          <label className="mb-1 block text-sm">
            <span className="mb-1 block text-muted-foreground">What is counted</span>
            <select
              className="h-9 w-full rounded-md border border-border bg-background px-3 text-sm"
              value={metric}
              onChange={(e) => setMetric(e.target.value as ObjectiveMetric)}
            >
              {metrics.map((info) => (
                <option key={info.metric} value={info.metric}>
                  {info.label}
                </option>
              ))}
            </select>
          </label>
          {selectedMetric && (
            <p className="mb-3 text-xs text-muted-foreground">
              {selectedMetric.description}{" "}
              <span className="italic">Applies to: {selectedMetric.applies_to}.</span>
            </p>
          )}
          <label className="mb-3 block text-sm">
            <span className="mb-1 block text-muted-foreground">How many</span>
            <Input
              type="number"
              min={1}
              max={100}
              value={target}
              onChange={(e) => setTarget(e.target.value)}
            />
          </label>
          <label className="mb-4 flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={isRequired}
              onChange={(e) => setIsRequired(e.target.checked)}
            />
            <span>
              Required
              <span className="block text-xs text-muted-foreground">
                Unrequired criteria are shown and counted, but never block completion.
              </span>
            </span>
          </label>
          <Button type="submit" disabled={labId === null || !label.trim()}>
            Add criterion
          </Button>
        </form>
      </div>
    </main>
  );
}
